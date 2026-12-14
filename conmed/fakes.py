"""A scripted stand-in model for the dry run and the tests. Not a real model.

It plays every role by looking the case up among the cases it was given and working from the answer key, with
mistakes planted on purpose, so that the pipeline has differences to score: more mistakes without tools than with;
alerts missed; and, for the code checks to act on, false alerts that rest on wrong arithmetic, right alerts with a
made-up quote or a wrong number, alerts for a drug it did not look up, a needs_review with no basis, an answer that
leaves a line of the list out, and a "not recorded" that does not matter sent to a person. When an answer comes back
from a code check it corrects some of these and not others. Its mistakes depend only
on the case, the line and the criterion, never on the order of calls, so the plain-Python team and the LangGraph team
see the same model.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from typing import Any

from .knowledge import catalog
from .llm import LLMResponse, ToolCall
from .rules import Med, apply_rule, apply_trial, load_rules
from .runtime import REJECTED
from .tools import days_between


def _h(*parts: Any) -> int:
    return int(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:10], 16)


class ScriptedConmedLLM:
    temperature = None

    def __init__(self, cases: list[dict[str, Any]] | None = None, trials: dict[str, dict[str, Any]] | None = None,
                 faults: bool = True):
        """With faults=False it plants no mistake: every answer is the answer key's. The pipeline must then get every
        case right, which is how the tests check that no step of it bends a right answer."""
        self._h = _h if faults else (lambda *parts: 4)   # 4 is none of the numbers that trigger a planted mistake
        self.trials = trials or load_rules()
        self.cat = catalog()
        self._cases: dict[str, list[dict[str, Any]]] = {}
        self._lock = threading.Lock()
        self.register(cases or [])

    def register(self, cases: list[dict[str, Any]]) -> None:
        with self._lock:
            for case in cases:
                group = self._cases.setdefault(case["text"].splitlines()[0] + "|" + case["reference_date"], [])
                if not any(known["text"] == case["text"] for known in group):
                    group.append(case)

    def _case(self, text: str) -> dict[str, Any] | None:
        """The case a message is about. Several lists can be of one participant (the same list reordered or with a
        line added, in the reliability checks); the one whose whole text is in the message is meant, the longest if
        one list is the start of another."""
        first = re.search(r"^Participant P-\d+.*$", text, re.M)
        reference = re.search(r"Reference date[^:]*: (\d{4}-\d{2}-\d{2})", text)
        group = self._cases.get(f"{first.group(0)}|{reference.group(1)}", []) if first and reference else []
        if len(group) > 1:
            group = sorted((case for case in group if case["text"] in text), key=lambda case: -len(case["text"]))
        return group[0] if group else None

    # --- the entry point ------------------------------------------------------------------------------------------

    def chat(self, messages, tools=None, tool_choice=None) -> LLMResponse:
        user = messages[1]["content"]
        names = [t["function"]["name"] for t in (tools or [])]
        final = names[-1]
        results = [m for m in messages if m.get("role") == "tool"]
        forced = isinstance(tool_choice, dict)
        usage = {"prompt_tokens": sum(len(str(m.get("content") or "")) for m in messages) // 4, "completion_tokens": 120}
        usage["total_tokens"] = usage["prompt_tokens"] + usage["completion_tokens"]
        if final == "submit_rules":
            return self._reply(final, self._rules(user), usage)
        case = self._case(user)
        if case is None:
            raise ValueError("the scripted model was asked about a case it was not given")
        lookups = [n for n in names if n != final]
        if final == "submit_findings":
            return self._checker(case, user, lookups, results, forced, usage)
        if lookups and not results and not forced:
            return LLMResponse(None, self._lookups(case, lookups), usage)
        second = any(REJECTED in str(m.get("content")) for m in results)   # its first answer came back from a code check
        if final == "submit_medications":
            return self._reply(final, self._medications(case, second), usage)
        mode = "single_tools" if lookups else "single_no_tools"
        return self._reply(final, self._review(case, mode, user, second), usage)

    def _checker(self, case, user, lookups, results, forced, usage) -> LLMResponse:
        """A checker's turns: lookups, an answer, and, if the code check sends the answer back, one more lookup when
        that is what was missing and then a second answer."""
        cid = self._criterion(user)[0]
        skipped = self._skipped(case, cid)
        came_back = next((n for n, m in enumerate(results) if REJECTED in str(m.get("content"))), None)
        if came_back is None:
            if not results and not forced:
                return LLMResponse(None, self._lookups(case, lookups, skip=skipped), usage)
            return self._reply("submit_findings", self._findings(case, user, second=False), usage)
        if skipped and came_back == len(results) - 1 and not forced:   # nothing looked up since the answer came back
            return LLMResponse(None, [ToolCall(f"call_r{n}", "drug_facts", {"ingredient": name})
                                      for n, name in enumerate(sorted(skipped), start=1)], usage)
        return self._reply("submit_findings", self._findings(case, user, second=True), usage)

    @staticmethod
    def _reply(name: str, args: dict[str, Any], usage: dict[str, int]) -> LLMResponse:
        return LLMResponse(None, [ToolCall("call_1", name, args)], usage)

    # --- roles --------------------------------------------------------------------------------------------------------

    def _rules(self, user: str) -> dict[str, Any]:
        nct = re.search(r"\(((?:NCT|MADE-)\d+)\)", user).group(1)   # a registry id, or a made-up protocol's
        rules = [{"criterion": r["criterion"], "restricts": r["label"], "checklist": "see the criterion"}
                 for r in self.trials.get(nct, {}).get("rules", [])]
        # one criterion that is not about medications at all, as an over-eager reader would add
        extra = next((m.group(1) for m in re.finditer(r"^([IE]\d+): .*contracepti", user, re.M)), None)
        if extra and extra not in [r["criterion"] for r in rules]:
            rules.append({"criterion": extra, "restricts": "contraception", "checklist": "picked by mistake"})
        return {"rules": rules}

    @staticmethod
    def _criterion(user: str) -> tuple[str, str]:
        """(id, text) of the criterion in a checker's message."""
        found = re.search(r"^YOUR CRITERION[^\n]*\n([IE]\d+): (.*)$", user, re.M)
        return found.group(1), found.group(2)

    def _skipped(self, case: dict[str, Any], cid: str) -> set[str]:
        """Ingredients of the planted medication that this checker does not look up at first (one case in seven)."""
        if case["criterion"] != cid or not case["target_line"] or self._h("skip", case["case_id"], cid) % 7:
            return set()
        return set(case["medications"][case["target_line"] - 1]["ingredients"])

    def _lookups(self, case: dict[str, Any], tools: list[str], skip: set[str] | None = None) -> list[ToolCall]:
        calls = []
        for med in case["medications"]:
            if "lookup_medication" in tools:
                calls.append(("lookup_medication", {"name": med["text"].split(". ", 1)[1].split(";")[0]}))
            if "drug_facts" in tools:
                calls += [("drug_facts", {"ingredient": name}) for name in med["ingredients"] if name not in (skip or set())]
            if "prednisone_equivalent" in tools and med["daily_dose"] and "glucocorticoid" in med["classes"] and med["route"] == "oral":
                calls.append(("prednisone_equivalent", {"ingredient": med["ingredients"][0], "mg_per_day": med["daily_dose"]}))
            if "days_before_reference" in tools and med["last"]:
                calls.append(("days_before_reference", {"date": med["last"]}))
        return [ToolCall(f"call_{n}", name, args) for n, (name, args) in enumerate(calls, start=1)]

    def _medications(self, case: dict[str, Any], second: bool = False) -> dict[str, Any]:
        """The medication agent's answer. Now and then it leaves the last line out (and adds it when the answer comes
        back, except in rare cases), or sends the list as JSON text."""
        out = []
        for med in case["medications"]:
            slip = self._h("normalize", case["case_id"], med["line"]) % 29 == 0   # now and then the dose is misread
            dose = med["daily_dose"]
            out.append({
                "line": med["line"], "written": med["written"], "ingredients": med["ingredients"], "route": med["route"],
                "systemic": self.cat.is_systemic(med["route"]), "daily_dose_mg": (dose * 2 if slip and dose else dose),
                "state": {"single": "single_dose"}.get(med["status"], med["status"]), "last_dose_date": med["last"],
                "start_date": med["start"], "not_recorded": [{"dose": "dose", "last_date": "last_dose_date", "start_date": "start_date"}[m]
                                                               for m in med["missing"]], "note": ""})
        roll = self._h("handoff", case["case_id"])
        if roll % 29 == 0 or (roll % 11 == 0 and not second):
            out = out[:-1]
        return {"medications": json.dumps(out) if roll % 13 == 0 else out}

    def _truth(self, case: dict[str, Any], med: dict[str, Any], criterion: str | None = None):
        trial = self.trials[case["nct_id"]]
        fields = {k: med[k] for k in Med.__dataclass_fields__}
        if criterion is None:
            return apply_trial(trial, Med(**fields), case["reference_date"], self.cat)
        rule = next((r for r in trial["rules"] if r["criterion"] == criterion), None)
        return apply_rule(rule, Med(**fields), case["reference_date"], self.cat) if rule else None

    def _findings(self, case: dict[str, Any], user: str, second: bool) -> dict[str, Any]:
        """One checker's answer. `second` is its answer after the code check sent the first one back."""
        cid, text = self._criterion(user)
        findings = []
        for med in case["medications"]:
            outcome = self._truth(case, med, cid)
            if outcome is None:
                return {"applies": False, "findings": []}   # not a medication rule after all
            target = med["line"] == case["target_line"] and case["criterion"] == cid
            decoy = med["line"] == case.get("decoy_line") and case["criterion"] == cid and self._h("decoy", case["case_id"]) % 9 == 0
            if decoy:   # a fact that is not recorded and does not matter, sent to a person all the same
                findings.append({"line": med["line"], "evidence": text[:70], "reason": "not recorded", "status": "needs_review",
                                 "basis": "not_recorded", "risk": 0.4})
                continue
            if outcome.status == "ok" and not target:
                continue
            status = outcome.status
            roll = self._h("check", case["case_id"], med["line"], cid) % 14
            gives_in = self._h("second", case["case_id"], med["line"], cid) % 2 == 0   # corrects itself when sent back
            steroid = bool(med["daily_dose"]) and "glucocorticoid" in med["classes"] and med["route"] == "oral"
            numbers: dict[str, Any] = {}
            if steroid:
                numbers["prednisone_mg_per_day"] = self.cat.prednisone_equivalent(med["ingredients"][0], med["daily_dose"])
            if med["last"]:
                numbers["days_before_reference"] = days_between(case["reference_date"], med["last"])
            basis = ("not_recorded" if outcome.missing else "discretion") if status == "needs_review" else "none"
            evidence = text[:70]
            if roll == 0 and target and status != "ok":
                status, basis = "ok", "none"        # a checker's mistake: an alert missed
            elif roll == 0 and target:
                # a near miss flagged, by wrong arithmetic where there is any; taken back when the check returns it
                if not (second and numbers):
                    status = "prohibited"
                    if "days_before_reference" in numbers:
                        numbers["days_before_reference"] = max(1, numbers["days_before_reference"] // 4)
                    elif steroid:
                        numbers["prednisone_mg_per_day"] *= 3
            elif roll == 1 and steroid and not second:
                numbers["prednisone_mg_per_day"] *= 3   # a right alert with wrong arithmetic, corrected when sent back
            elif roll == 2 and not (second and gives_in):
                evidence = "this wording is not in the criterion"   # a made-up quote, corrected half the time
            elif roll == 3 and target and status == "ok" and not (second and gives_in):
                status = "needs_review"             # a near miss sent to a person with no basis; decided half the time
            findings.append({"line": med["line"], "evidence": evidence, **numbers, "reason": outcome.why or "scripted",
                             "status": status, "basis": basis, "risk": {"prohibited": 0.9, "needs_review": 0.5, "ok": 0.1}[status]})
        return {"applies": True, "findings": findings}

    def _review(self, case: dict[str, Any], mode: str, user: str, second: bool = False) -> dict[str, Any]:
        every = 6 if mode == "single_tools" else 3   # without tools the stand-in errs twice as often
        out = []
        for med in case["medications"]:
            outcome = self._truth(case, med)
            status = outcome.status
            if med["line"] == case["target_line"] and self._h(mode, case["case_id"], med["line"]) % every == 0:
                status = "ok" if status != "ok" else "prohibited"
            if med["line"] == case.get("decoy_line") and self._h(mode, "decoy", case["case_id"]) % 7 == 0:
                status = "needs_review"   # a fact that is not recorded and does not matter
            criterion = outcome.criterion or (case["criterion"] if status != "ok" else "")
            text = re.search(rf"^{re.escape(criterion)}: (.*)$", user, re.M) if criterion else None
            quoted = text.group(1)[:70] if text and self._h(mode, "quote", case["case_id"]) % 5 else "said in its own words"   # one in five paraphrases
            out.append({"line": med["line"], "ingredient": ", ".join(med["ingredients"]), "criterion": criterion,
                        "evidence": quoted if status != "ok" else "", "reason": outcome.why or "scripted", "status": status,
                        "risk": {"prohibited": 0.85, "needs_review": 0.5, "ok": 0.08}[status]})
        if self._h("handoff", mode, case["case_id"]) % 19 == 0 and not second:
            out = out[:-1]   # a line left out, added when the answer comes back
        return {"medications": out}
