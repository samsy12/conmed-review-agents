"""Run the study: build the cases, then have every system review every case.

    python -m conmed.run cases --set dev            # write the development cases (made by code; no model call)
    python -m conmed.run review --set dev --limit 6 # try six cases with every system first
    python -m conmed.run review --set dev           # then all of them
    python -m conmed.run status --set dev
    python -m conmed.run all --scripted --data-dir dryrun/data   # dry run with the scripted stand-in model
    python -m conmed.run gate                       # has the development run with the current prompts passed?
    python -m conmed.run freeze                     # open the test set for the prompts and code as they are now

There are three case sets (--set): "dev", for developing the prompts; "test", which uses other trials and is run
once at the end; and "constructed", made-up protocols whose criteria were written from their rules by code
(conmed/constructed.py), also run once. Each set's rows go to data/<set>/. LLM_MODEL names the model; LLM_BASE_URL
and LLM_API_KEY say where it is. Every step skips work already done and redoes failures, so it is safe to stop and
run again.

The test set is closed to real models until `freeze` has recorded which prompts, code and rule specs it is to be
run with. `freeze` refuses until the development set has been run with the same prompts and passed its gate
(dev_gate, below). A review of the test set with other prompts, other code or other rule specs is refused. The dry
run (--scripted) and other data folders are not held back: no model sees a test case there.

A person's check of the answer key (conmed/audit.py) is not a condition of the freeze. The freeze records whether
one had been made, and every report says so.

The lock goes by REVIEW_CODE, the version in which anything a review depends on last changed, and not by the version
of the whole package. So a later version that only adds data sets or analyses can finish or score a test run that an
earlier one began. The constructed set opens with the test set: a real model reviews it only with the frozen prompts
and code.

A step stops at once, without recording failures, when the provider refuses requests for a reason no retry can fix
(no credit, a bad key, an unknown model). It also stops when many attempts in a row fail. Exit codes: 0, nothing left
to do; 2, the step stopped and its cause must be fixed first; 3, some calls failed, and running the step again redoes
only those.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from . import constructed
from .agents import PROMPT_VERSION, SYSTEMS, make_reviewer, trial_header
from .cases import build_cases, fingerprint, shown
from .criteria import Criteria, eligibility_text, parse_criteria
from .llm import FatalLLMError
from .rules import load_rules
from .trial_facts import extract_facts
from .utils import load_jsonl

ROOT = Path(__file__).parent.parent
TRIALS = ROOT / "data" / "trials.jsonl"
FREEZE = ROOT / "data" / "test" / "freeze.json"   # which prompts and code the test set is to be run with
DEV_GATE = 0.95   # share of right decisions every system must reach on the development set before the freeze
# The version in which anything a review depends on last changed: the agents and their prompts, the tools, the drug
# reference, the rule specs and the lists of the development and test sets. The lock on the test set records and
# compares this, so versions that add other data sets or analyses stay able to finish and score the same test run.
# tests/test_run_safety.py holds a hash of those files: change one of them and this constant has to change too.
REVIEW_CODE = "2026-12-10.3"
SETS = ("dev", "test", constructed.SET)
SCRIPTED = "scripted (dry run)"
GIVE_UP_AFTER = 12  # stop a step when this many attempts in a row fail: the setup or the service is at fault
EXIT_STOPPED, EXIT_UNFINISHED = 2, 3


class Halt(SystemExit):
    """Ends the run with a message for the reader and an exit code for whatever started it (see the module text)."""

    def __init__(self, message: str, exit_code: int):
        super().__init__(message)
        self.exit_code = exit_code


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    """An append-only JSONL file that several threads can write to."""

    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()
        path.parent.mkdir(parents=True, exist_ok=True)

    def rows(self) -> list[dict[str, Any]]:
        return load_jsonl(self.path)

    def write(self, row: dict[str, Any]) -> None:
        line = json.dumps({**row, "timestamp_utc": now()})
        with self.lock, self.path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")


def latest_ok(rows: list[dict[str, Any]], model: str, cases: list[dict[str, Any]] | None = None,
              prompt_version: str | None = None) -> dict[tuple[str, str], dict[str, Any]]:
    """The last successful row for each (case, system) from one model; later rows replace earlier ones. With `cases`,
    a row counts only if it was made on the list as it is now. With `prompt_version`, only if made with those prompts."""
    marks = {case["case_id"]: fingerprint(case) for case in cases} if cases is not None else None
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        if row.get("status") != "ok" or row.get("model") != model:
            continue
        if prompt_version is not None and row.get("prompt_version") != prompt_version:
            continue
        if marks is not None and marks.get(row["case_id"]) != row.get("case_hash"):
            continue
        out[(row["case_id"], row["system"])] = row
    return out


def fatal_cause(exc: BaseException) -> FatalLLMError | None:
    """The refusal behind an exception, if there is one. Thread pools and graph engines may wrap what an agent raised."""
    seen: set[int] = set()
    stack: list[BaseException | None] = [exc]
    while stack:
        item = stack.pop()
        if item is None or id(item) in seen:
            continue
        seen.add(id(item))
        if isinstance(item, FatalLLMError):
            return item
        stack += [item.__cause__, item.__context__, *getattr(item, "exceptions", ())]
    return None


def run_parallel(units: list[Any], work: Callable[[Any], str | None], workers: int, label: str) -> None:
    """Run work(unit) for every unit. work returns None on success or a short error message; it raises only for a
    refusal that no retry can fix, which stops the step."""
    if not units:
        print(f"{label}: nothing to do")
        return
    start, done, streak = time.monotonic(), 0, 0
    stop = threading.Event()
    reason: list[tuple[str, str]] = []  # why the step stopped, and what to do about it

    def guarded(unit: Any) -> str | None:
        if stop.is_set():
            return "skipped"
        try:
            return work(unit)
        except Exception as exc:  # noqa: BLE001 - work records ordinary failures itself; only refusals reach here
            fatal = fatal_cause(exc)
            if fatal is None:
                raise
            if not stop.is_set():
                stop.set()
                reason.append((f"the model API refused the request, and trying again cannot fix that.\n  {fatal}",
                               "Fix the cause (add API credit, or check the key and the model name), then run this "
                               "step again."))
            return "skipped"

    print(f"{label}: {len(units)} to do with {workers} workers")
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for future in as_completed([pool.submit(guarded, unit) for unit in units]):
            outcome = future.result()
            if stop.is_set():
                continue  # let the calls already in flight finish; start nothing new
            done += 1
            streak = 0 if outcome is None else streak + 1
            if streak >= GIVE_UP_AFTER:
                stop.set()
                reason.append((f"{streak} attempts in a row failed. Latest error:\n  {outcome}",
                               "If that error is a rate limit or an overloaded server, wait a few minutes and run "
                               "this step again. Otherwise it says what to fix first."))
                continue
            if done % 10 == 0 or done == len(units):
                elapsed = time.monotonic() - start
                left = elapsed / done * (len(units) - done)
                print(f"  {done}/{len(units)} done, about {left / 60:.0f} min left", flush=True)
    if reason:
        why, advice = reason[0]
        raise Halt(f"\n{label} STOPPED: {why}\n\nNothing is lost: finished work is saved, and failures are not "
                   f"counted as answers. {advice}", EXIT_STOPPED)


# --- the model -----------------------------------------------------------------------------------------------------

def model_name(scripted: bool) -> str:
    if scripted:
        return SCRIPTED
    name = os.environ.get("LLM_MODEL", "")
    if not name:
        raise SystemExit("Set LLM_MODEL (and LLM_BASE_URL, LLM_API_KEY), or use --scripted.")
    return name


def llm_factory(model: str, scripted: bool, cases: list[dict[str, Any]], rules: dict[str, dict[str, Any]] | None = None
                ) -> Callable[[], Any]:
    """A function that gives each worker thread its own client for this model. `rules` are the rule specs of the
    cases' trials; only the scripted stand-in uses them, to make its answers."""
    if scripted:
        from .fakes import ScriptedConmedLLM

        shared = ScriptedConmedLLM(cases, rules)
        return lambda: shared
    from .config import Settings
    from .llm import OpenAICompatibleLLM

    settings = Settings.from_env()
    local = threading.local()

    def get():
        if getattr(local, "llm", None) is None:
            local.llm = OpenAICompatibleLLM(settings.llm_base_url, model, settings.llm_api_key, settings.llm_timeout_s,
                                            max_retries=5, temperature=settings.llm_temperature,
                                            max_completion_tokens=settings.llm_max_tokens)
        return local.llm
    return get


def provider(scripted: bool) -> str:
    return "none" if scripted else urlparse(os.environ.get("LLM_BASE_URL", "")).netloc


def engine_name(requested: str) -> str:
    if requested != "auto":
        return requested
    try:
        import langgraph  # noqa: F401

        return "langgraph"
    except ImportError:
        return "plain"


# --- the steps -----------------------------------------------------------------------------------------------------

def rules_for(set_name: str) -> dict[str, dict[str, Any]]:
    """The rule specs behind a set's cases: the made-up protocols for the constructed set, the curated trials otherwise."""
    return constructed.load_rules() if set_name == constructed.SET else load_rules()


def step_cases(args) -> list[dict[str, Any]]:
    """Build the set's cases and write them once. They are made by code, so a second build must give the same file."""
    path = args.data_dir / "cases.jsonl"
    cases = build_cases(rules_for(args.set), args.set)
    if path.exists():
        on_disk = load_jsonl(path)
        if on_disk != cases:
            raise SystemExit(f"{path} differs from what the generator builds now: the rule specs, the drug reference or the "
                             "generator changed after the cases were written. Reviews already made belong to the old "
                             "cases. Move the folder aside to start again with the new ones.")
        return cases
    args.data_dir.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(case) + "\n" for case in cases), encoding="utf-8")
    kinds: dict[str, int] = {}
    for case in cases:
        kinds[case["kind"]] = kinds.get(case["kind"], 0) + 1
    source = "data/constructed/rules.json" if args.set == constructed.SET else "data/rules/curated_rules.json"
    manifest = {"set": args.set, "cases": len(cases), "trials": len({c["nct_id"] for c in cases}), "by_kind": kinds,
                "made_by": f"conmed/cases.py from {source} and conmed/knowledge/catalog.json; no model call",
                "written_utc": now()}
    (args.data_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"Wrote {len(cases)} {args.set} cases from {manifest['trials']} trials: " + ", ".join(f"{v} {k}" for k, v in kinds.items()))
    return cases


def select(cases: list[dict[str, Any]], limit: int | None) -> list[dict[str, Any]]:
    """All cases, or `limit` of them spread evenly over the set so that a quick test sees several kinds."""
    if not limit or limit >= len(cases):
        return cases
    step = len(cases) / limit
    return [cases[int(i * step)] for i in range(limit)]


def trial_inputs(set_name: str = "") -> dict[str, tuple[str, Criteria]]:
    """The header and the numbered criteria of every trial of a set, as the agents see them."""
    out = {}
    for record in load_jsonl(constructed.TRIALS if set_name == constructed.SET else TRIALS):
        facts = extract_facts(record["study"])
        out[facts.nct_id] = (trial_header(facts), parse_criteria(eligibility_text(record["study"])))
    return out


def systems_of(args) -> list[str]:
    chosen = [s.strip() for s in (args.systems or "").split(",") if s.strip()] or list(SYSTEMS)
    unknown = set(chosen) - set(SYSTEMS)
    if unknown:
        raise SystemExit(f"Unknown system(s): {', '.join(sorted(unknown))}. Choose from: {', '.join(SYSTEMS)}")
    return chosen


def step_review(args, model: str, cases: list[dict[str, Any]]) -> None:
    store = Store(args.data_dir / "reviews.jsonl")
    chosen = select(cases, args.limit)
    done = latest_ok(store.rows(), model, cases, PROMPT_VERSION)
    systems = systems_of(args)
    engine = engine_name(args.engine)
    inputs = trial_inputs(args.set)
    pending = [(case, system) for case in chosen for system in systems if (case["case_id"], system) not in done]
    get_llm = llm_factory(model, args.scripted, cases, rules_for(args.set))

    def work(unit: tuple[dict[str, Any], str]) -> str | None:
        case, system = unit
        header, criteria = inputs[case["nct_id"]]
        base = {"case_id": case["case_id"], "case_hash": fingerprint(case), "nct_id": case["nct_id"], "set": args.set,
                "system": system, "model": model, "provider": provider(args.scripted),
                "engine": engine if system == "team" else "", "prompt_version": PROMPT_VERSION}
        llm = get_llm()
        try:
            review = make_reviewer(system, llm, engine)(header, criteria, shown(case))   # shown: never the answer key
            row = {**base, "status": "ok", "decision": review.decision, "medications": review.medications, "calls": review.calls,
                   "lookups": review.lookups, "usage": review.usage, "seconds": review.seconds, "detail": review.detail}
        except Exception as exc:  # noqa: BLE001 - one failed review must not stop the run
            if fatal_cause(exc):
                raise
            row = {**base, "status": "error", "error": f"{type(exc).__name__}: {exc}"[:300]}
        store.write({**row, "temperature": getattr(llm, "temperature", None)})  # None: the model's default
        return row.get("error") if row["status"] != "ok" else None

    print(f"Reviewing {len(chosen)} {args.set} cases with {', '.join(systems)} (team engine: {engine})")
    run_parallel(pending, work, args.workers, "Reviewing")


def step_status(args, model: str, cases: list[dict[str, Any]]) -> int:
    """Print where the set stands, and return how many reviews are still to do."""
    chosen = select(cases, args.limit)
    rows = Store(args.data_dir / "reviews.jsonl").rows()
    done = latest_ok(rows, model, cases, PROMPT_VERSION)
    systems = systems_of(args)
    wanted = {(c["case_id"], s) for c in chosen for s in systems}
    print(f"Cases: {len(cases)} in the {args.set} set" + (f", {len(chosen)} selected (--limit)" if args.limit else "")
          + f" | model: {model} | prompts: {PROMPT_VERSION}")
    marks = {case["case_id"]: fingerprint(case) for case in cases}
    earlier = sum(1 for r in rows if r.get("status") == "ok" and r.get("model") == model
                  and (r.get("prompt_version") != PROMPT_VERSION or marks.get(r["case_id"]) != r.get("case_hash")))
    if earlier:
        print(f"({earlier} reviews in the file were made with earlier prompts or on an earlier version of a list. They "
              "are kept, and not counted.)")
    for system in systems:
        print(f"Reviewed by {system}: {sum(1 for key in done if key in wanted and key[1] == system)} of {len(chosen)}")
    open_errors = {(r["case_id"], r["system"]): r for r in rows if r.get("model") == model and r.get("status") == "error"
                   and r.get("prompt_version") == PROMPT_VERSION
                   and (r["case_id"], r["system"]) in wanted and (r["case_id"], r["system"]) not in done}
    if open_errors:
        last = list(open_errors.values())[-1]
        print(f"{len(open_errors)} reviews failed and are not yet redone (the review step redoes them). "
              f"Latest error: {last.get('error', '')[:200]}")
    return len(wanted - set(done))


# --- the lock on the test set ----------------------------------------------------------------------------------------

def code_version() -> str:
    """The version of the whole package (the VERSION file). The lock goes by REVIEW_CODE, not by this."""
    path = ROOT / "VERSION"
    return path.read_text(encoding="utf-8").strip() if path.exists() else ""


def dev_gate(data_dir: Path | None = None) -> str | None:
    """Why the development run made with the prompts as they are now does not open the test set, or None if it does.
    It must be complete, must not have cleared a list that has a restricted medication, and every system must have
    decided at least DEV_GATE of the lists right. The rule was fixed before the run it is applied to
    (docs/analysis_plan.md); it exists so that a fault shows on the development set and not on the test set."""
    from . import evaluate

    data = evaluate.load(data_dir or ROOT / "data" / "dev")
    model = os.environ.get("LLM_MODEL") or (data["models"][0] if len(data["models"]) == 1 else "")
    table, _, systems = evaluate.build(data, model, PROMPT_VERSION)
    if table.empty or table["case_id"].nunique() < len(data["cases"]) or set(systems) != set(SYSTEMS):
        return f"the development set has not been reviewed in full by every system with prompts {PROMPT_VERSION}"
    if table[table["system"].isin(systems)]["unsafe_clear"].any():
        return "the development run cleared a list that has a restricted medication"
    low = [system for system in systems if table[table["system"] == system]["right"].mean() < DEV_GATE]
    if low:
        return f"on the development set, {', '.join(low)} decided fewer than {DEV_GATE:.0%} of the lists right"
    return None


def step_freeze() -> dict[str, Any]:
    """Record the prompts, the code and the rule specs that the test set is to be run with, and whether a person had
    checked the answer key by then. Refused until the development run with these prompts has passed its gate, and
    refused once the test set has been reviewed with other prompts, other code or other rule specs."""
    from . import audit

    held = dev_gate()
    if held:
        raise Halt(f"\nNOT FROZEN: {held}. The test set stays closed until a development run with these prompts has "
                   "passed.", EXIT_STOPPED)
    now_frozen = {"prompt_version": PROMPT_VERSION, "code_version": REVIEW_CODE, "specs_hash": audit.specs_hash()}
    if FREEZE.exists():
        earlier = json.loads(FREEZE.read_text(encoding="utf-8"))
        same = all(earlier.get(key) == value for key, value in now_frozen.items())
        if not same and any(r.get("status") == "ok" and r.get("model") != SCRIPTED for r in load_jsonl(FREEZE.parent / "reviews.jsonl")):
            raise Halt(f"\nNOT FROZEN: the test set has already been reviewed with prompts {earlier.get('prompt_version')}, "
                       f"code {earlier.get('code_version')} and rule specs {earlier.get('specs_hash')}. A second run with "
                       "others would no longer be a held-out result.", EXIT_STOPPED)
        if same:
            return earlier
    record = {**now_frozen, "answer_key_checked_by_a_person": audit.gap() is None, "frozen_utc": now()}
    FREEZE.parent.mkdir(parents=True, exist_ok=True)
    FREEZE.write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")
    return record


def test_set_closed() -> str | None:
    """Why a real model may not review the test set now, or None when it may."""
    from . import audit

    if not FREEZE.exists():
        return ("the prompts and the code have not been frozen for it. Finish development on the dev set, then run: "
                "python -m conmed.run freeze")
    frozen = json.loads(FREEZE.read_text(encoding="utf-8"))
    if (frozen.get("prompt_version"), frozen.get("code_version")) != (PROMPT_VERSION, REVIEW_CODE):
        return (f"it was frozen for prompts {frozen.get('prompt_version')} and code {frozen.get('code_version')}, and this is "
                f"prompts {PROMPT_VERSION} and code {REVIEW_CODE}")
    if frozen.get("specs_hash") != audit.specs_hash():
        return "the rule specs, which decide the answer key, were changed after the freeze"
    return None


def main() -> None:
    from .utils import load_dotenv as _load_dotenv

    _load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=["cases", "review", "all", "status", "gate", "freeze"])
    parser.add_argument("--set", default="dev", choices=list(SETS),
                        help="dev (default): for developing; test: run once at the end; constructed: made-up protocols, run once")
    parser.add_argument("--data-dir", type=Path, default=None, help="default: data/<set>")
    parser.add_argument("--limit", type=int, default=None, help="only N cases, spread over the set (for a quick test)")
    parser.add_argument("--workers", type=int, default=4, help="cases in flight at once")
    parser.add_argument("--systems", default=None, help=f"comma-separated; default: all. Choose from: {', '.join(SYSTEMS)}")
    parser.add_argument("--engine", default="auto", choices=["auto", "langgraph", "plain"],
                        help="how the team runs: LangGraph if installed, else plain Python")
    parser.add_argument("--scripted", action="store_true", help="dry run with the scripted stand-in model")
    args = parser.parse_args()
    if args.step == "gate":
        held = dev_gate()
        print(f"The development run does not open the test set: {held}." if held else
              f"The development run with prompts {PROMPT_VERSION} passes its gate: every case reviewed, no unsafe clear, and "
              f"every system at {DEV_GATE:.0%} right decisions or more.")
        raise SystemExit(EXIT_STOPPED if held else 0)
    if args.step == "freeze":
        from . import audit

        record = step_freeze()
        print(f"The test set is open for prompts {record['prompt_version']} and code {record['code_version']} "
              f"(recorded {record['frozen_utc']} in {FREEZE.relative_to(ROOT)}).")
        print(f"Answer key: {audit.status_line()} The reports say so.")
        return
    if args.data_dir is None:
        args.data_dir = ROOT / "data" / args.set
    cases = step_cases(args)
    if args.step == "cases":
        print(f"{len(cases)} cases in {args.data_dir / 'cases.jsonl'}")
        return
    model = model_name(args.scripted)
    if args.set == "test" and args.step in ("review", "all") and not args.scripted and args.data_dir.resolve() == FREEZE.parent.resolve():
        closed = test_set_closed()
        if closed:
            raise Halt(f"\nSTOPPED: the held-out test set is closed: {closed}.", EXIT_STOPPED)
    if (args.set == constructed.SET and args.step in ("review", "all") and not args.scripted
            and args.data_dir.resolve() == constructed.FOLDER.resolve()):
        closed = test_set_closed()
        if closed:
            raise Halt(f"\nSTOPPED: the constructed set is run once, with the prompts and code frozen for the test set, and "
                       f"the test set is closed: {closed}.", EXIT_STOPPED)
    if args.step in ("review", "all"):
        try:
            step_review(args, model, cases)
        except SystemExit:
            step_status(args, model, cases)  # show what is saved before reporting why the step stopped
            raise
    left = step_status(args, model, cases)
    if left and args.step != "status":
        raise Halt(f"\nNOT FINISHED: {left} reviews still to do, because some calls failed. Run this step again: it "
                   "redoes only what is missing.", EXIT_UNFINISHED)


def cli() -> None:
    """The command line: a Halt becomes its message and its exit code."""
    try:
        main()
    except Halt as halt:
        sys.stdout.flush()
        print(halt.code, file=sys.stderr, flush=True)
        raise SystemExit(halt.exit_code) from None


if __name__ == "__main__":
    cli()
