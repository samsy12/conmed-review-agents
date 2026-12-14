"""The team as a LangGraph graph.

    START -> read_rules ─┐
    START -> normalize  ─┴-> dispatch -> check x N (one Send per rule, in parallel) -> finish -> [human_review] -> END

- read_rules and normalize start together and run in the same step.
- dispatch waits for both, then fans out one checker per rule with the Send API. Each checker gets only what it
  needs: its rule, the medication agent's table and the case. Code checks a checker's answer inside the node and
  sends it back once if an alert cannot be traced (conmed/agents.py: check_rule).
- finish merges the checkers' findings (reducers collect them) and checks every alert again (conmed/verify.py).
- human_review exists only in graphs built with human_review=True and a checkpointer. If anything is not ok, the graph
  pauses with interrupt(); a pharmacist's or coordinator's decisions resume it (Command(resume=...)) on the same
  thread id.

The nodes call the same functions as the plain-Python team (conmed/agents.py), so both engines send the same
requests; tests check that they reach the same answers with the same number of calls.
"""

from __future__ import annotations

import operator
import threading
import time
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, Send, interrupt

from .agents import Review, _review, check_rule, finish_team, normalize, read_rules
from .criteria import Criteria
from .llm import ChatModel
from .rules import decide
from .runtime import AgentRun


class TeamState(TypedDict, total=False):
    header: str
    criteria: dict
    case: dict
    rules: list                                  # from the rule reader
    meds: list                                   # from the medication agent
    rule: dict                                   # one rule, in the packet sent to a checker
    findings: Annotated[list, operator.add]      # from the checkers
    receipts: Annotated[list, operator.add]      # every lookup made by any agent
    traces: Annotated[list, operator.add]        # per checker: its first answer and what the code check sent back
    meds_sent_back: int                          # how often the medication agent's answer went back for missing lines
    runs: Annotated[list, operator.add]          # calls, lookups and tokens of each agent
    medications: list                            # the final entries, one per line
    detail: dict
    human: dict                                  # a person's decisions


def _run(agent: str, run: AgentRun) -> dict[str, Any]:
    return {"agent": agent, "calls": run.calls, "lookups": run.lookups, "usage": run.usage, "seconds": run.seconds}


def build_team_graph(llm: ChatModel, human_review: bool = False, checkpointer: Any = None):
    graph = StateGraph(TeamState)

    def read_rules_node(state: TeamState) -> dict[str, Any]:
        rules, run = read_rules(llm, state["header"], Criteria.from_dict(state["criteria"]))
        return {"rules": rules, "runs": [_run("rule reader", run)]}

    def normalize_node(state: TeamState) -> dict[str, Any]:
        meds, run, receipts = normalize(llm, state["case"])
        return {"meds": meds, "receipts": receipts, "meds_sent_back": len(run.rejected), "runs": [_run("medication agent", run)]}

    def dispatch(state: TeamState) -> dict[str, Any]:
        return {"runs": []}   # a join: runs once, after the rule reader and the medication agent have both written

    def fan_out(state: TeamState) -> list[Send] | str:
        if not state.get("rules"):
            return "finish"
        return [Send("check", {"criteria": state["criteria"], "case": state["case"], "meds": state["meds"], "rule": rule})
                for rule in state["rules"]]

    def check(state: TeamState) -> dict[str, Any]:
        rule = state["rule"]
        text = Criteria.from_dict(state["criteria"]).by_id()[rule["criterion"]].text
        findings, run, receipts, trace = check_rule(llm, rule, text, state["meds"], state["case"])
        return {"findings": findings, "receipts": receipts, "traces": [trace], "runs": [_run(f"checker {rule['criterion']}", run)]}

    def finish(state: TeamState) -> dict[str, Any]:
        medications, detail = finish_team(state["case"], Criteria.from_dict(state["criteria"]), state.get("rules", []),
                                          state.get("meds", []), state.get("findings", []), state.get("receipts", []),
                                          state.get("traces", []), state.get("meds_sent_back", 0))
        return {"medications": medications, "detail": detail}

    def after_finish(state: TeamState) -> str:
        flagged = any(m["status"] != "ok" for m in state.get("medications", []))
        return "human_review" if human_review and flagged else END

    def human_review_node(state: TeamState) -> dict[str, Any]:
        flagged = [m for m in state["medications"] if m["status"] != "ok"]
        # The graph stops here and its state is checkpointed. interrupt() returns only when someone resumes the
        # thread with Command(resume={line number: "ok", "prohibited" or "needs_review"}); the node then runs again.
        answers = interrupt({"question": "Please confirm or change each alert.",
                             "alerts": [{"line": m["line"], "status": m["status"], "criterion": m["criterion"], "reason": m["reason"]}
                                        for m in flagged]})
        decided = {int(line): status for line, status in (answers or {}).items() if status in ("ok", "prohibited", "needs_review")}
        medications = [{**m, "status": decided[m["line"]], "decided_by": "person"} if m["line"] in decided else m
                       for m in state["medications"]]
        return {"medications": medications, "human": {str(k): v for k, v in decided.items()}}

    graph.add_node("read_rules", read_rules_node)
    graph.add_node("normalize", normalize_node)
    graph.add_node("dispatch", dispatch)
    graph.add_node("check", check)
    graph.add_node("finish", finish)
    graph.add_edge(START, "read_rules")
    graph.add_edge(START, "normalize")
    graph.add_edge("read_rules", "dispatch")
    graph.add_edge("normalize", "dispatch")
    graph.add_conditional_edges("dispatch", fan_out, ["check", "finish"])
    graph.add_edge("check", "finish")
    targets = [END]
    if human_review:
        graph.add_node("human_review", human_review_node)
        graph.add_edge("human_review", END)
        targets.append("human_review")
    graph.add_conditional_edges("finish", after_finish, targets)
    return graph.compile(checkpointer=checkpointer) if checkpointer is not None else graph.compile()


def initial_state(header: str, criteria: Criteria, case: dict[str, Any]) -> dict[str, Any]:
    return {"header": header, "criteria": criteria.to_dict(), "case": case, "rules": [], "meds": [], "findings": [],
            "receipts": [], "traces": [], "runs": []}


def as_review(state: dict[str, Any], seconds: float) -> Review:
    """The graph's final state as the same Review the plain-Python team returns."""
    runs = [AgentRun(args={}, usage=r["usage"], calls=r["calls"], lookups=r["lookups"], seconds=r["seconds"]) for r in state.get("runs", [])]
    detail = dict(state.get("detail", {}))
    if state.get("human"):
        detail["human"] = state["human"]
    return _review(state.get("medications", []), runs, seconds, detail)


_graphs = threading.local()


def run_team_graph(llm: ChatModel, header: str, criteria: Criteria, case: dict[str, Any]) -> Review:
    cache = getattr(_graphs, "by_llm", None)
    if cache is None:
        cache = _graphs.by_llm = {}
    compiled = cache.get(id(llm))
    if compiled is None:
        compiled = cache[id(llm)] = build_team_graph(llm)
    start = time.monotonic()
    return as_review(compiled.invoke(initial_state(header, criteria, case)), time.monotonic() - start)


def memory_checkpointer():
    try:
        from langgraph.checkpoint.memory import InMemorySaver
    except ImportError:  # older LangGraph releases
        from langgraph.checkpoint.memory import MemorySaver as InMemorySaver
    return InMemorySaver()


def start_with_human_review(llm: ChatModel, header: str, criteria: Criteria, case: dict[str, Any], thread_id: str,
                            checkpointer: Any):
    """Run the team until it finishes or pauses for a person. Returns (graph, config, state, question or None)."""
    graph = build_team_graph(llm, human_review=True, checkpointer=checkpointer)
    config = {"configurable": {"thread_id": thread_id}}
    state = graph.invoke(initial_state(header, criteria, case), config)
    return graph, config, state, pending_question(graph, config, state)


def pending_question(graph: Any, config: dict, state: dict[str, Any]) -> dict | None:
    """The payload of a pending interrupt, or None when the graph ran to the end."""
    interrupts = state.get("__interrupt__") if isinstance(state, dict) else None
    if interrupts:
        return interrupts[0].value
    snapshot = graph.get_state(config)  # releases that do not report interrupts in the result
    if getattr(snapshot, "next", ()):
        for task in getattr(snapshot, "tasks", ()):
            for item in getattr(task, "interrupts", ()):
                return item.value
    return None


def resume_with_decisions(graph: Any, config: dict, decisions: dict[int, str]) -> dict[str, Any]:
    """Resume a paused thread with a person's decisions and return the finished state."""
    return graph.invoke(Command(resume={str(k): v for k, v in decisions.items()}), config)


def final_decision(state: dict[str, Any]) -> str:
    return decide([m["status"] for m in state.get("medications", [])])
