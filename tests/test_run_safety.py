"""The batch runner: it resumes, it never records a refusal as an answer, and it says when work is left undone."""

import argparse
import json
import sys

import pytest

from conmed import run
from conmed.fakes import ScriptedConmedLLM
from conmed.llm import FatalLLMError, LLMError

NO_CREDIT = 'model API returned HTTP 400: {"error":{"message":"Your credit balance is too low to access the API."}}'


class Failing(ScriptedConmedLLM):
    """The scripted model, except that calls chosen by `when` raise `error`."""

    def __init__(self, cases, error, when=lambda count, final_tool: True):
        super().__init__(cases)
        self.error, self.when, self.count = error, when, 0

    def chat(self, messages, tools=None, tool_choice=None):
        with self._lock:
            self.count += 1
            count = self.count
        if self.when(count, tools[-1]["function"]["name"]):
            raise self.error
        return super().chat(messages, tools, tool_choice)


def namespace(tmp_path, **changes):
    base = dict(data_dir=tmp_path / "data", set="dev", limit=8, workers=3, systems=None, engine="plain", scripted=True)
    return argparse.Namespace(**{**base, **changes})


def rows(tmp_path):
    path = tmp_path / "data" / "reviews.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def use(monkeypatch, model):
    monkeypatch.setattr(run, "llm_factory", lambda name, scripted, cases, rules=None: lambda: model)


def test_fatal_cause_looks_through_wrapped_exceptions():
    fatal = FatalLLMError("no credit")
    try:
        try:
            raise fatal
        except FatalLLMError as exc:
            raise RuntimeError("a node failed") from exc
    except RuntimeError as wrapped:
        assert run.fatal_cause(wrapped) is fatal
    assert run.fatal_cause(ValueError("ordinary")) is None
    assert run.fatal_cause(ExceptionGroup("several", [ValueError("x"), fatal])) is fatal


def test_a_run_resumes_and_does_nothing_twice(tmp_path, capsys):
    args = namespace(tmp_path)
    cases = run.step_cases(args)
    run.step_review(args, run.SCRIPTED, cases)
    first = rows(tmp_path)
    assert len(first) == 8 * 3 and all(r["status"] == "ok" for r in first)
    assert {r["system"] for r in first} == {"single_no_tools", "single_tools", "team"}
    row = next(r for r in first if r["system"] == "team")
    assert (row["model"], row["provider"], row["engine"], row["set"]) == (run.SCRIPTED, "none", "plain", "dev")
    assert row["prompt_version"] and row["timestamp_utc"] and "temperature" in row and set(row["detail"]) >= {"rules", "verifier"}
    run.step_review(args, run.SCRIPTED, cases)
    assert rows(tmp_path) == first and "nothing to do" in capsys.readouterr().out
    assert run.step_status(args, run.SCRIPTED, cases) == 0


def test_changed_prompts_or_a_changed_list_mean_the_review_is_done_again(tmp_path, monkeypatch, capsys):
    args = namespace(tmp_path, systems="single_no_tools", limit=5)
    cases = run.step_cases(args)
    run.step_review(args, run.SCRIPTED, cases)
    assert len(rows(tmp_path)) == 5 and len(rows(tmp_path)[0]["case_hash"]) == 12
    monkeypatch.setattr(run, "PROMPT_VERSION", "the-next-version")
    assert run.step_status(args, run.SCRIPTED, cases) == 5
    assert "5 reviews in the file were made with earlier prompts" in capsys.readouterr().out
    run.step_review(args, run.SCRIPTED, cases)
    saved = rows(tmp_path)
    assert len(saved) == 10 and [r["prompt_version"] for r in saved[5:]] == ["the-next-version"] * 5   # the old rows stay in the file
    capsys.readouterr()
    assert run.step_status(args, run.SCRIPTED, cases) == 0
    assert "5 reviews in the file were made with earlier prompts" in capsys.readouterr().out      # still said once they are redone

    chosen = run.select(cases, 5)
    edited = [dict(c, text=c["text"] + "\n9. aspirin 81 mg daily; ongoing") if c is chosen[0] else c for c in cases]
    assert len(run.latest_ok(saved, run.SCRIPTED, edited, "the-next-version")) == 4


def test_limit_spreads_the_sample_over_the_set(dev_cases):
    chosen = run.select(dev_cases, 6)
    assert len(chosen) == 6 and len({c["nct_id"] for c in chosen}) >= 3 and len({c["kind"] for c in chosen}) >= 2
    assert run.select(dev_cases, None) == dev_cases == run.select(dev_cases, 10_000)


def test_ordinary_failures_are_recorded_and_redone(tmp_path, monkeypatch, capsys, dev_cases):
    args = namespace(tmp_path, systems="single_no_tools")
    cases = run.step_cases(args)
    use(monkeypatch, Failing(dev_cases, LLMError("model API returned HTTP 529: overloaded"), when=lambda count, tool: count % 4 == 0))
    run.step_review(args, run.SCRIPTED, cases)
    first = rows(tmp_path)
    failed = [r for r in first if r["status"] == "error"]
    assert len(first) == 8 and len(failed) == 2 and "529" in failed[0]["error"] and "decision" not in failed[0]
    assert run.step_status(args, run.SCRIPTED, cases) == 2
    assert "2 reviews failed and are not yet redone" in capsys.readouterr().out

    use(monkeypatch, ScriptedConmedLLM(dev_cases))
    run.step_review(args, run.SCRIPTED, cases)
    assert len(rows(tmp_path)) == 10 and run.step_status(args, run.SCRIPTED, cases) == 0   # only the two were redone


def test_a_refusal_stops_the_step_and_is_not_recorded_as_a_failed_review(tmp_path, monkeypatch, dev_cases):
    args = namespace(tmp_path, workers=2)
    cases = run.step_cases(args)
    use(monkeypatch, Failing(dev_cases, FatalLLMError(NO_CREDIT), when=lambda count, tool: count > 5))
    with pytest.raises(run.Halt) as stopped:
        run.step_review(args, run.SCRIPTED, cases)
    message = str(stopped.value.code)
    assert stopped.value.exit_code == run.EXIT_STOPPED and "STOPPED" in message and "credit balance is too low" in message
    assert "Nothing is lost" in message and "add API credit" in message
    saved = rows(tmp_path)
    assert all(r["status"] == "ok" for r in saved) and len(saved) < 24     # nothing the refusal touched was written


def test_a_refusal_inside_the_team_is_seen_through_its_threads(tmp_path, monkeypatch, dev_cases):
    args = namespace(tmp_path, systems="team", limit=4)
    cases = run.step_cases(args)
    use(monkeypatch, Failing(dev_cases, FatalLLMError(NO_CREDIT), when=lambda count, tool: tool == "submit_findings"))
    with pytest.raises(run.Halt) as stopped:
        run.step_review(args, run.SCRIPTED, cases)
    assert stopped.value.exit_code == run.EXIT_STOPPED and rows(tmp_path) == []


def test_many_failures_in_a_row_stop_the_step(tmp_path, monkeypatch, dev_cases):
    args = namespace(tmp_path, systems="single_no_tools", limit=40, workers=1)
    cases = run.step_cases(args)
    use(monkeypatch, Failing(dev_cases, LLMError("model API returned HTTP 429: rate limited")))
    with pytest.raises(run.Halt) as stopped:
        run.step_review(args, run.SCRIPTED, cases)
    assert stopped.value.exit_code == run.EXIT_STOPPED and f"{run.GIVE_UP_AFTER} attempts in a row failed" in str(stopped.value.code)
    assert run.GIVE_UP_AFTER <= len(rows(tmp_path)) < 40


def test_exit_code_says_when_work_is_left(tmp_path, monkeypatch, capsys, dev_cases):
    argv = ["conmed.run", "all", "--scripted", "--data-dir", str(tmp_path / "data"), "--limit", "8", "--engine", "plain",
            "--systems", "single_no_tools", "--workers", "1"]
    monkeypatch.setattr(sys, "argv", argv)
    use(monkeypatch, Failing(dev_cases, LLMError("model API returned HTTP 500"), when=lambda count, tool: count == 3))
    with pytest.raises(SystemExit) as unfinished:
        run.cli()
    assert unfinished.value.code == run.EXIT_UNFINISHED
    captured = capsys.readouterr()
    assert "NOT FINISHED: 1 reviews still to do" in captured.err and "Reviewed by single_no_tools: 7 of 8" in captured.out

    use(monkeypatch, ScriptedConmedLLM(dev_cases))
    run.cli()                                                    # a second pass finishes and exits normally
    assert "Reviewed by single_no_tools: 8 of 8" in capsys.readouterr().out


def test_status_is_shown_before_a_stop_is_reported(tmp_path, monkeypatch, capsys, dev_cases):
    monkeypatch.setattr(sys, "argv", ["conmed.run", "review", "--scripted", "--data-dir", str(tmp_path / "data"), "--limit", "8",
                                      "--engine", "plain", "--workers", "1"])
    use(monkeypatch, Failing(dev_cases, FatalLLMError(NO_CREDIT), when=lambda count, tool: count > 2))
    with pytest.raises(SystemExit) as stopped:
        run.cli()
    captured = capsys.readouterr()
    assert stopped.value.code == run.EXIT_STOPPED and "STOPPED" in captured.err and "Reviewed by team: 0 of 8" in captured.out


def test_changed_cases_are_refused(tmp_path):
    args = namespace(tmp_path)
    run.step_cases(args)
    path = tmp_path / "data" / "cases.jsonl"
    lines = path.read_text().splitlines()
    path.write_text("\n".join(lines[:-1]) + "\n")
    with pytest.raises(SystemExit, match="differs from what the generator builds now"):
        run.step_cases(args)


def test_cases_step_writes_a_manifest_and_no_review(tmp_path):
    args = namespace(tmp_path)
    cases = run.step_cases(args)
    manifest = json.loads((tmp_path / "data" / "manifest.json").read_text())
    assert manifest["cases"] == len(cases) == 143 and manifest["trials"] == 10 and "no model call" in manifest["made_by"]
    assert not (tmp_path / "data" / "reviews.jsonl").exists()


def test_a_model_name_is_required_without_the_scripted_flag(monkeypatch):
    monkeypatch.delenv("LLM_MODEL", raising=False)
    with pytest.raises(SystemExit, match="Set LLM_MODEL"):
        run.model_name(False)
    assert run.model_name(True) == run.SCRIPTED


def test_unknown_system_names_are_refused(tmp_path):
    with pytest.raises(SystemExit, match="Unknown system"):
        run.systems_of(namespace(tmp_path, systems="team,committee"))


# --- the lock on the test set ---------------------------------------------------------------------------------------------

@pytest.fixture()
def study(tmp_path, monkeypatch):
    """A study folder of its own: nothing frozen, no check of the answer key recorded."""
    from conmed import audit

    monkeypatch.setattr(run, "FREEZE", tmp_path / "data" / "test" / "freeze.json")
    monkeypatch.setattr(audit, "RESULT", tmp_path / "rule_audit.json")
    monkeypatch.setattr(run, "dev_gate", lambda data_dir=None: None)      # the development run has passed; tested on its own below
    monkeypatch.setenv("LLM_MODEL", "a-real-model")
    return tmp_path


def checked(**changes):
    """Record a check of the answer key: complete and current unless changed."""
    from conmed import audit

    record = {"reviewer": "A. B.", "date": "2026-12-11", "specs_hash": audit.specs_hash(), "rules": 44, "confirmed": 44,
              "not_confirmed": [], "not_answered": []}
    audit.RESULT.write_text(json.dumps({**record, **changes}))


def review_the_test_set(monkeypatch, *more):
    monkeypatch.setattr(sys, "argv", ["run", "review", "--set", "test", "--data-dir", str(run.FREEZE.parent), "--limit", "2", *more])
    run.main()


def test_a_real_model_cannot_review_the_test_set_before_the_freeze(study, monkeypatch):
    with pytest.raises(run.Halt, match="the held-out test set is closed: the prompts and the code have not been frozen") as stop:
        review_the_test_set(monkeypatch)
    assert stop.value.exit_code == run.EXIT_STOPPED and not (run.FREEZE.parent / "reviews.jsonl").exists()
    review_the_test_set(monkeypatch, "--scripted")              # the dry run is not held back: no model sees a test case
    stored = [json.loads(line) for line in (run.FREEZE.parent / "reviews.jsonl").read_text().splitlines()]
    assert len(stored) == 6 and {row["model"] for row in stored} == {run.SCRIPTED}


def test_the_freeze_does_not_wait_for_a_check_of_the_answer_key_and_records_whether_one_was_made(study):
    from conmed import audit

    record = run.step_freeze()                                   # no check recorded: the test set opens all the same
    assert json.loads(run.FREEZE.read_text()) == record
    assert set(record) == {"prompt_version", "code_version", "specs_hash", "answer_key_checked_by_a_person", "frozen_utc"}
    assert (record["prompt_version"], record["code_version"]) == (run.PROMPT_VERSION, run.REVIEW_CODE) and run.code_version()
    assert record["specs_hash"] == audit.specs_hash() and record["answer_key_checked_by_a_person"] is False
    assert run.test_set_closed() is None
    assert run.step_freeze() == record                           # freezing the same thing twice changes nothing
    for gap in ({"not_answered": ["NCT1-E2", "NCT1-E3"], "confirmed": 42}, {"not_confirmed": [{"rule_id": "NCT1-E2", "notes": "x"}], "confirmed": 43},
                {"specs_hash": "an earlier one"}):
        run.FREEZE.unlink()
        checked(**gap)
        assert run.step_freeze()["answer_key_checked_by_a_person"] is False     # a check with a gap is not a check
    run.FREEZE.unlink()
    checked()
    assert run.step_freeze()["answer_key_checked_by_a_person"] is True
    assert run.test_set_closed() is None


def test_a_check_recorded_after_the_freeze_does_not_change_what_the_freeze_says(study):
    assert run.step_freeze()["answer_key_checked_by_a_person"] is False
    checked()
    assert run.step_freeze()["answer_key_checked_by_a_person"] is False and run.test_set_closed() is None


def test_the_test_set_stays_closed_to_other_prompts_and_to_rule_specs_that_changed(study, monkeypatch):
    from conmed import audit

    run.step_freeze()
    frozen = run.PROMPT_VERSION
    monkeypatch.setattr(run, "PROMPT_VERSION", "2099-01-01")
    assert f"it was frozen for prompts {frozen}" in run.test_set_closed() and "this is prompts 2099-01-01" in run.test_set_closed()
    with pytest.raises(run.Halt, match="the held-out test set is closed: it was frozen for prompts"):
        review_the_test_set(monkeypatch)
    monkeypatch.setattr(run, "PROMPT_VERSION", frozen)
    assert run.test_set_closed() is None
    monkeypatch.setattr(audit, "specs_hash", lambda: "the specs were edited")
    assert run.test_set_closed() == "the rule specs, which decide the answer key, were changed after the freeze"
    with pytest.raises(run.Halt, match="the held-out test set is closed: the rule specs, which decide the answer key, were changed"):
        review_the_test_set(monkeypatch)
    assert run.step_freeze()["specs_hash"] == "the specs were edited"     # nothing has been reviewed yet: the freeze may still move
    assert run.test_set_closed() is None


def test_a_second_test_run_with_other_prompts_or_other_rule_specs_is_refused(study, monkeypatch):
    from conmed import audit

    run.step_freeze()
    monkeypatch.setattr(run, "PROMPT_VERSION", "2099-01-01")
    assert run.step_freeze()["prompt_version"] == "2099-01-01"   # nothing has been reviewed yet: the freeze may still move
    (run.FREEZE.parent / "reviews.jsonl").write_text(json.dumps({"status": "ok", "model": run.SCRIPTED}) + "\n")
    monkeypatch.setattr(run, "PROMPT_VERSION", "2099-02-02")
    assert run.step_freeze()["prompt_version"] == "2099-02-02"   # dry-run rows are not a test run
    (run.FREEZE.parent / "reviews.jsonl").write_text(json.dumps({"status": "ok", "model": "a-real-model"}) + "\n")
    monkeypatch.setattr(run, "PROMPT_VERSION", "2099-03-03")
    with pytest.raises(run.Halt, match="already been reviewed with prompts 2099-02-02, code .* A second run with others would no longer be a held-out result"):
        run.step_freeze()
    assert json.loads(run.FREEZE.read_text())["prompt_version"] == "2099-02-02"
    monkeypatch.setattr(run, "PROMPT_VERSION", "2099-02-02")
    assert run.step_freeze()["prompt_version"] == "2099-02-02"   # the same freeze again is no second run
    monkeypatch.setattr(audit, "specs_hash", lambda: "the answer key was edited after the test run")
    with pytest.raises(run.Halt, match="already been reviewed with prompts 2099-02-02"):
        run.step_freeze()
    assert run.test_set_closed() == "the rule specs, which decide the answer key, were changed after the freeze"


def test_the_freeze_waits_for_a_development_run_that_passed(study, monkeypatch):
    for held in ("the development set has not been reviewed in full by every system with prompts X",
                 "the development run cleared a list that has a restricted medication"):
        monkeypatch.setattr(run, "dev_gate", lambda data_dir=None, held=held: held)
        with pytest.raises(run.Halt, match=f"NOT FROZEN: {held}"):
            run.step_freeze()
        assert not run.FREEZE.exists()


REVIEWED_WITH = ["conmed/agents.py", "conmed/runtime.py", "conmed/verify.py", "conmed/tools.py", "conmed/graph.py", "conmed/llm.py",
                 "conmed/criteria.py", "conmed/trial_facts.py", "conmed/knowledge/__init__.py", "conmed/knowledge/catalog.json",
                 "data/trials.jsonl", "data/dev/cases.jsonl", "data/test/cases.jsonl"]


def test_what_a_review_depends_on_is_as_it_was_frozen():
    """The lock goes by run.REVIEW_CODE, so that later versions can finish and score the same test run. That is only
    honest while nothing a review depends on has changed: the agents and their prompts, the agent loop, the code
    checks, the tools, the model client, the reading of criteria, the drug reference, the trials and the lists of
    both sets. This test holds their hash. If it fails, one of them changed: a test run made after that is another
    study, so REVIEW_CODE and this hash change together, and docs/analysis_plan.md says why."""
    import hashlib

    digest = hashlib.sha256()
    for name in REVIEWED_WITH:
        digest.update(name.encode() + b"\0" + (run.ROOT / name).read_bytes().replace(b"\r\n", b"\n"))
    assert (run.REVIEW_CODE, digest.hexdigest()[:20]) == ("2026-12-10.3", "665bf07806d8d80c91bb")


def test_a_later_version_of_the_package_can_finish_a_test_run_that_an_earlier_one_began(study, monkeypatch):
    """The freeze as version 2026-12-10.3 wrote it, with test reviews already made under it."""
    from conmed import audit

    run.FREEZE.parent.mkdir(parents=True)
    written_earlier = {"prompt_version": run.PROMPT_VERSION, "code_version": "2026-12-10.3", "specs_hash": audit.specs_hash(),
                       "answer_key_checked_by_a_person": False, "frozen_utc": "2026-12-10T22:15:00+00:00"}
    run.FREEZE.write_text(json.dumps(written_earlier, indent=1) + "\n")
    (run.FREEZE.parent / "reviews.jsonl").write_text(json.dumps({"status": "ok", "model": "a-real-model"}) + "\n")
    monkeypatch.setattr(run, "code_version", lambda: "2099-01-01.9")          # the package has moved on
    assert run.test_set_closed() is None                                     # still open for the same prompts and review code
    assert run.step_freeze() == written_earlier                              # and the freeze is kept as it was
    assert json.loads(run.FREEZE.read_text()) == written_earlier
    monkeypatch.setattr(run, "REVIEW_CODE", "2099-01-01")                    # but not once what a review depends on has changed
    assert "it was frozen for prompts 2026-12-10b and code 2026-12-10.3" in run.test_set_closed()
    with pytest.raises(run.Halt, match="already been reviewed with prompts 2026-12-10b, code 2026-12-10.3"):
        run.step_freeze()


def test_the_development_gate(tmp_path, dev_cases, monkeypatch):
    """Complete, no unsafe clear, and every system at 95% or more: checked on stored reviews of the scripted model."""
    monkeypatch.delenv("LLM_MODEL", raising=False)
    folder = tmp_path / "data"
    args = namespace(tmp_path, limit=None, workers=4)
    cases = run.step_cases(args)
    assert "has not been reviewed in full by every system" in run.dev_gate(folder)             # nothing reviewed yet

    monkeypatch.setattr(run, "llm_factory", lambda model, scripted, cases, rules=None: (lambda: ScriptedConmedLLM(cases, faults=False)))
    run.step_review(namespace(tmp_path, limit=20, workers=4), run.SCRIPTED, cases)
    assert "has not been reviewed in full by every system" in run.dev_gate(folder)             # only 20 of 143 cases
    run.step_review(args, run.SCRIPTED, cases)
    assert run.dev_gate(folder) is None                                                         # a model that makes no mistakes passes

    stored = rows(tmp_path)
    worse = [dict(r) for r in stored]
    restricted = {c["case_id"] for c in cases if c["decision"] != "clear"}
    victim = next(r for r in worse if r["system"] == "single_tools" and r["case_id"] in restricted)
    victim["decision"] = "clear"
    victim["medications"] = [{**m, "status": "ok"} for m in victim["medications"]]
    (folder / "reviews.jsonl").write_text("".join(json.dumps(r) + "\n" for r in worse))
    assert run.dev_gate(folder) == "the development run cleared a list that has a restricted medication"

    worse = [dict(r) for r in stored]
    clear = [c["case_id"] for c in cases if c["decision"] == "clear"][:10]                      # 10 of 143 wrong: 93%
    for r in worse:
        if r["system"] == "team" and r["case_id"] in clear:
            r["decision"] = "needs_review"
            r["medications"] = [{**m, "status": "needs_review"} if m["line"] == 1 else m for m in r["medications"]]
    (folder / "reviews.jsonl").write_text("".join(json.dumps(r) + "\n" for r in worse))
    assert run.dev_gate(folder) == "on the development set, team decided fewer than 95% of the lists right"
