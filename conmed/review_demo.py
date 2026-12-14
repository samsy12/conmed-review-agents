"""Human review in the loop: the team pauses on an alert, a person decides, the same run resumes.

    python -m conmed.review_demo --scripted                      # dry run, no key needed; asks you at the prompt
    python -m conmed.review_demo --scripted --answers 5=ok       # decide on the command line: line 5 is ok
    python -m conmed.review_demo --case NCT05665361-E12-P1       # a real model (LLM_* settings in .env)

What it shows: the LangGraph graph is built with a checkpointer and a human_review node. When the team's answer has
an alert, the node calls interrupt(): the run stops and its state is saved under a thread id. Nothing is waiting in
memory; the answer can come a minute or a week later, from another process if the checkpointer is a database. A
Command(resume=...) with the person's decisions continues the run from the saved state, without calling any agent
again. Needs LangGraph (pip install -r requirements.txt).
"""

from __future__ import annotations

import argparse
import sys
import uuid

from .cases import build_cases, shown
from .rules import STATUSES, load_rules
from .run import llm_factory, model_name, trial_inputs
from .utils import load_dotenv


def parse_answers(text: str) -> dict[int, str]:
    """'5=ok,2=prohibited' -> {5: 'ok', 2: 'prohibited'}"""
    out: dict[int, str] = {}
    for part in filter(None, (p.strip() for p in (text or "").split(","))):
        line, _, status = part.partition("=")
        if not line.strip().isdigit() or status.strip() not in STATUSES:
            raise SystemExit(f"Cannot read {part!r}. Write answers as line=status, with status one of: {', '.join(STATUSES)}")
        out[int(line)] = status.strip()
    return out


def ask(alerts: list[dict]) -> dict[int, str]:
    """Ask at the prompt; Enter keeps the team's status."""
    out: dict[int, str] = {}
    for alert in alerts:
        while True:
            typed = input(f"  Line {alert['line']} is {alert['status']}. Your decision ({'/'.join(STATUSES)}, Enter to keep): ").strip()
            if typed in ("", *STATUSES):
                break
        if typed:
            out[alert["line"]] = typed
    return out


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--case", default=None, help="a case id from the dev set (default: the first case with a prohibited medication)")
    parser.add_argument("--scripted", action="store_true", help="use the scripted stand-in model")
    parser.add_argument("--answers", default=None, help="decisions as line=status,line=status (default: ask at the prompt)")
    args = parser.parse_args()
    try:
        from .graph import final_decision, memory_checkpointer, resume_with_decisions, start_with_human_review
    except ImportError:
        raise SystemExit("This demo needs LangGraph: pip install -r requirements.txt") from None

    cases = build_cases(load_rules(), "dev")
    case = next((c for c in cases if c["case_id"] == args.case), None) if args.case else next(c for c in cases if c["kind"] == "prohibited")
    if case is None:
        raise SystemExit(f"No dev case is called {args.case}. Case ids are in data/dev/cases.jsonl.")
    header, criteria = trial_inputs()[case["nct_id"]]
    llm = llm_factory(model_name(args.scripted), args.scripted, cases)()
    thread = f"review-{uuid.uuid4().hex[:8]}"

    print(f"{header}\n\n{case['text']}\n")
    graph, config, state, question = start_with_human_review(llm, header, criteria, shown(case), thread, memory_checkpointer())
    if question is None:
        print(f"The team found nothing to review. Decision: {final_decision(state)}")
        return
    print(f"The run is paused (thread {thread}). {question['question']}")
    for alert in question["alerts"]:
        print(f"  Line {alert['line']}: {alert['status']} under {alert['criterion'] or '?'}. {alert['reason']}")
    if args.answers is not None:
        decisions = parse_answers(args.answers)
    elif sys.stdin.isatty():
        decisions = ask(question["alerts"])
    else:
        decisions = {}
        print("  (No terminal to ask at: keeping the team's statuses. Use --answers to decide.)")
    unknown = sorted(set(decisions) - {alert["line"] for alert in question["alerts"]})
    if unknown:
        print(f"  (Ignoring answers for lines that have no alert: {', '.join(map(str, unknown))})")
        decisions = {line: status for line, status in decisions.items() if line not in unknown}
    state = resume_with_decisions(graph, config, decisions)
    print("\nResumed from the saved state. Final answer:")
    for med in state["medications"]:
        if med["status"] != "ok" or med.get("decided_by"):
            who = "a person" if med.get("decided_by") else "the team"
            print(f"  Line {med['line']}: {med['status']} (decided by {who})")
    print(f"Decision for the participant: {final_decision(state)}")
    print(f"What the answer key says: {case['decision']}")


if __name__ == "__main__":
    main()
