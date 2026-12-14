"""The agent loop: a model calls lookup tools until it submits its answer with one final tool.

    run = run_agent(llm, system, user, toolbox, FINAL_TOOL, validate=check)
    run.args      the arguments of the final tool call (the agent's answer)
    run.rejected  answers that `validate` sent back, with what was wrong

The loop is bounded: at most `max_steps` model calls, then one more in which the final tool is forced. A model that
answers in text instead of calling a tool is reminded twice. Tool errors go back to the model as tool results; only
a model-API failure raises.

`validate` is a guardrail in code. It gets the answer and returns what is wrong with it, as sentences the model can
act on (an empty list accepts the answer). A rejected answer goes back to the model once, as the result of its own
tool call, with room for one more lookup and a new answer. The second answer is taken as it is: whatever is still
wrong with it is for the caller to deal with.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from .llm import ChatModel, LLMError, assistant_message, json_from_text
from .tools import Toolbox


REJECTED = "Not accepted by the code check."   # how a rejected answer's tool result starts


class AgentError(LLMError):
    """The agent ended without a usable answer."""


@dataclass
class AgentRun:
    args: dict[str, Any]
    usage: dict[str, int] = field(default_factory=dict)
    calls: int = 0            # model calls
    lookups: int = 0          # tool calls other than the final one
    seconds: float = 0.0
    forced: bool = False      # True if the answer came only after the step limit forced it
    rejected: list[dict[str, Any]] = field(default_factory=list)   # answers sent back by validate: {"args", "problems"}


def add_usage(total: dict[str, int], more: dict[str, int] | None) -> dict[str, int]:
    out = dict(total)
    for key, value in (more or {}).items():
        if isinstance(value, int):
            out[key] = out.get(key, 0) + value
    return out


def final_tool(name: str, description: str, properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": properties, "required": required}}}


def run_agent(llm: ChatModel, system: str, user: str, toolbox: Toolbox | None, final: dict[str, Any], max_steps: int = 8,
              validate: Callable[[dict[str, Any]], list[str]] | None = None, max_rejections: int = 1) -> AgentRun:
    """Run one agent to its answer."""
    final_name = final["function"]["name"]
    required = final["function"]["parameters"].get("required", [])
    tools = (toolbox.schemas if toolbox else []) + [final]
    messages: list[dict[str, Any]] = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    run = AgentRun(args={})
    start = time.monotonic()
    reminders, step, limit = 0, 0, max_steps

    def usable(args: Any) -> bool:
        return isinstance(args, dict) and "__invalid_json__" not in args and all(key in args for key in required)

    while True:
        last = step >= limit
        step += 1
        if last:   # out of steps: the next call must be the answer
            messages.append({"role": "user", "content": f"You have used all your steps. Call {final_name} now with your best answer."})
        # The model chooses its tool on every step but the last. Forcing a tool makes some models skip their thinking,
        # and an agent without lookup tools should get to think as much as one with them.
        choice = {"type": "function", "function": {"name": final_name}} if last else None
        response = llm.chat(messages, tools=tools, tool_choice=choice)
        run.calls += 1
        run.usage = add_usage(run.usage, response.usage)
        answer = next((c for c in response.tool_calls if c.name == final_name), None)
        lookups = [c for c in response.tool_calls if c.name != final_name]
        if answer is not None and not lookups and usable(answer.arguments):
            check = validate is not None and not last and len(run.rejected) < max_rejections
            problems = validate(answer.arguments) if check else []
            if not problems:
                run.args, run.forced = answer.arguments, last
                break
            # The guardrail sends the answer back once, as the result of the model's own call.
            run.rejected.append({"args": answer.arguments, "problems": problems})
            limit = max(limit, step + 2)   # room for one more lookup and a new answer before the forced step
            messages.append(assistant_message(response))
            messages.append({"role": "tool", "tool_call_id": answer.id, "content": json.dumps({
                "error": f"{REJECTED} " + " ".join(problems) + f" Correct this, then call {final_name} again by itself with "
                         "your whole answer. You may use a lookup tool first."})})
            continue
        if not response.tool_calls:
            from_text = json_from_text(response.content)
            if usable(from_text):
                run.args, run.forced = from_text, last
                break
            if last or reminders >= 2:
                raise AgentError(f"no call to {final_name} after {run.calls} model calls")
            reminders += 1
            if (response.content or "").strip():   # an empty reply is not echoed: providers refuse empty messages
                messages.append({"role": "assistant", "content": response.content})
            messages.append({"role": "user", "content": f"Answer by calling a tool. When you are ready, call {final_name}."})
            continue
        if last:
            raise AgentError(f"{final_name} was called with unusable arguments at the step limit")
        # Give every tool call its result. An answer sent together with lookups, or one that cannot be read, is
        # handed back so that the model answers after it has seen the lookups.
        messages.append(assistant_message(response))
        for call in response.tool_calls:
            if call.name == final_name:
                content = {"error": "not accepted: read the lookup results first, then call this tool again by itself"
                           if lookups else f"not accepted: the arguments must be valid JSON with {', '.join(required)}"}
            else:
                content = toolbox.call(call.name, call.arguments) if toolbox else {"error": "you have no lookup tools"}
                run.lookups += 1
            messages.append({"role": "tool", "tool_call_id": call.id, "content": json.dumps(content)})
    run.seconds = round(time.monotonic() - start, 2)
    return run
