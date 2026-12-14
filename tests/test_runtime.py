"""The agent loop, with a model that plays a fixed script."""

import pytest

from conmed.llm import LLMResponse, ToolCall
from conmed.runtime import REJECTED, AgentError, final_tool, run_agent
from conmed.tools import Toolbox

FINAL = final_tool("submit", "Give the answer.", {"answer": {"type": "string"}}, ["answer"])


class Script:
    """Replies in order and remembers what it was sent."""

    def __init__(self, *replies):
        self.replies, self.seen = list(replies), []

    def chat(self, messages, tools=None, tool_choice=None):
        self.seen.append({"messages": [dict(m) for m in messages], "tools": [t["function"]["name"] for t in tools or []],
                          "tool_choice": tool_choice})
        reply = self.replies.pop(0)
        return reply if isinstance(reply, LLMResponse) else LLMResponse(None, reply, {"total_tokens": 10})


def call(name, **args):
    return ToolCall(f"id_{name}_{len(args)}", name, args)


def tools():
    return Toolbox(("drug_facts", "days_before_reference"), "2027-03-01", owner="test")


def test_lookups_then_answer():
    llm = Script([call("drug_facts", ingredient="warfarin"), call("days_before_reference", date="2027-02-01")],
                 [call("submit", answer="done")])
    box = tools()
    run = run_agent(llm, "system", "user", box, FINAL)
    assert run.args == {"answer": "done"} and (run.calls, run.lookups, run.forced) == (2, 2, False)
    assert run.usage == {"total_tokens": 20} and len(box.receipts) == 2
    results = [m for m in llm.seen[1]["messages"] if m["role"] == "tool"]
    assert len(results) == 2 and '"days_before_reference": 28' in results[1]["content"]
    assert llm.seen[0]["tools"] == ["drug_facts", "days_before_reference", "submit"]


def test_the_model_chooses_its_tool_until_the_step_limit():
    """Forcing a tool makes some models skip their thinking, so nothing is forced before the last step."""
    llm = Script([call("submit", answer="x")])
    run_agent(llm, "system", "user", None, FINAL)
    assert llm.seen[0]["tool_choice"] is None and llm.seen[0]["tools"] == ["submit"]


def test_an_answer_sent_with_lookups_is_handed_back():
    llm = Script([call("drug_facts", ingredient="warfarin"), call("submit", answer="too early")], [call("submit", answer="after reading")])
    run = run_agent(llm, "system", "user", tools(), FINAL)
    assert run.args == {"answer": "after reading"} and run.lookups == 1
    handed_back = [m for m in llm.seen[1]["messages"] if m["role"] == "tool" and "not accepted" in m["content"]]
    assert len(handed_back) == 1 and "read the lookup results first" in handed_back[0]["content"]


def test_unusable_arguments_are_sent_back_with_the_reason():
    llm = Script([ToolCall("a", "submit", {"__invalid_json__": "{oops"})], [call("submit", wrong_field=1)], [call("submit", answer="ok")])
    run = run_agent(llm, "system", "user", tools(), FINAL)
    assert run.args == {"answer": "ok"} and run.calls == 3 and run.lookups == 0
    assert "must be valid JSON with answer" in llm.seen[1]["messages"][-1]["content"]


def test_a_text_answer_is_read_if_it_is_json_and_reminded_if_not():
    llm = Script(LLMResponse('Here you go: {"answer": "from text"}', [], {}))
    assert run_agent(llm, "system", "user", None, FINAL).args == {"answer": "from text"}
    llm = Script(LLMResponse("I think it is fine.", [], {}), [call("submit", answer="called")])
    run = run_agent(llm, "system", "user", tools(), FINAL)
    assert run.args == {"answer": "called"} and "Answer by calling a tool" in llm.seen[1]["messages"][-1]["content"]


def test_messages_sent_back_are_ones_a_provider_accepts():
    """No empty assistant text: a reply with only tool calls goes back with null content, an empty reply not at all."""
    llm = Script(LLMResponse("", [], {}), LLMResponse("  ", [call("drug_facts", ingredient="warfarin")], {}),
                 LLMResponse("Now I can answer.", [call("submit", answer="done")], {}))
    run = run_agent(llm, "system", "user", tools(), FINAL)
    assert run.args == {"answer": "done"} and run.calls == 3
    sent = llm.seen[2]["messages"]
    assert [m["role"] for m in sent] == ["system", "user", "user", "assistant", "tool"]
    assert sent[3]["content"] is None and sent[3]["tool_calls"][0]["function"]["name"] == "drug_facts"
    assert sent[4]["tool_call_id"] == sent[3]["tool_calls"][0]["id"]
    assert all(m["content"] for m in sent if m["role"] != "assistant")


def test_three_text_answers_end_the_agent():
    llm = Script(*[LLMResponse("no tool call", [], {})] * 3)
    with pytest.raises(AgentError, match="no call to submit after 3 model calls"):
        run_agent(llm, "system", "user", tools(), FINAL)


def test_step_limit_forces_the_answer():
    lookups = [[call("drug_facts", ingredient="warfarin")] for _ in range(3)]
    llm = Script(*lookups, [call("submit", answer="forced")])
    run = run_agent(llm, "system", "user", tools(), FINAL, max_steps=3)
    assert run.args == {"answer": "forced"} and run.forced and (run.calls, run.lookups) == (4, 3)
    assert [s["tool_choice"] for s in llm.seen[:3]] == [None, None, None]
    assert llm.seen[3]["tool_choice"] == {"type": "function", "function": {"name": "submit"}}
    assert "used all your steps" in llm.seen[3]["messages"][-1]["content"]


def test_lookups_at_the_step_limit_end_the_agent():
    llm = Script(*[[call("drug_facts", ingredient="warfarin")] for _ in range(3)])
    with pytest.raises(AgentError, match="step limit"):
        run_agent(llm, "system", "user", tools(), FINAL, max_steps=2)


def test_a_tool_error_goes_to_the_model_and_the_loop_goes_on():
    llm = Script([call("days_before_reference", date="yesterday"), call("no_such_tool")], [call("submit", answer="recovered")])
    box = tools()
    run = run_agent(llm, "system", "user", box, FINAL)
    assert run.args == {"answer": "recovered"} and run.lookups == 2
    assert all("error" in r["result"] for r in box.receipts)


# --- the guardrail -----------------------------------------------------------------------------------------------------

def short(args):
    return [] if len(args["answer"]) <= 4 else [f"The answer {args['answer']!r} is longer than four letters."]


def test_a_guardrail_sends_an_answer_back_once_with_the_reason():
    llm = Script([call("submit", answer="too long")], [call("drug_facts", ingredient="warfarin")], [call("submit", answer="ok")])
    run = run_agent(llm, "system", "user", tools(), FINAL, validate=short)
    assert run.args == {"answer": "ok"} and (run.calls, run.lookups, run.forced) == (3, 1, False)
    assert run.rejected == [{"args": {"answer": "too long"}, "problems": ["The answer 'too long' is longer than four letters."]}]
    back = llm.seen[1]["messages"][-1]            # the rejection is the result of the model's own tool call
    assert back["role"] == "tool" and back["tool_call_id"] == llm.seen[1]["messages"][-2]["tool_calls"][0]["id"]
    assert REJECTED in back["content"] and "longer than four letters" in back["content"] and "call submit again by itself" in back["content"]


def test_the_second_answer_is_taken_even_if_the_guardrail_would_refuse_it():
    llm = Script([call("submit", answer="too long")], [call("submit", answer="still too long")])
    run = run_agent(llm, "system", "user", tools(), FINAL, validate=short)
    assert run.args == {"answer": "still too long"} and run.calls == 2 and len(run.rejected) == 1


def test_an_answer_that_passes_is_not_touched():
    llm = Script([call("submit", answer="ok")])
    run = run_agent(llm, "system", "user", tools(), FINAL, validate=short)
    assert run.args == {"answer": "ok"} and run.calls == 1 and run.rejected == []


def test_a_rejection_at_the_step_limit_still_leaves_room_to_repair():
    lookups = [[call("drug_facts", ingredient="warfarin")] for _ in range(2)]
    llm = Script(*lookups, [call("submit", answer="too long")], [call("drug_facts", ingredient="apixaban")], [call("submit", answer="ok")])
    run = run_agent(llm, "system", "user", tools(), FINAL, max_steps=3, validate=short)
    assert run.args == {"answer": "ok"} and (run.calls, run.lookups, run.forced) == (5, 3, False)
    assert all(s["tool_choice"] is None for s in llm.seen)      # nothing was forced: the rejection bought two more steps


def test_a_forced_answer_is_not_sent_back():
    llm = Script([call("drug_facts", ingredient="warfarin")], [call("submit", answer="too long")])
    run = run_agent(llm, "system", "user", tools(), FINAL, max_steps=1, validate=short)
    assert run.args == {"answer": "too long"} and run.forced and run.rejected == []
