"""The three systems under test, the prompts, and the team's agents.

    single_no_tools   one agent reads the criteria and the medication list and answers from what the model knows
    single_tools      the same agent with the lookup tools (drug reference, steroid converter, date counter)
    team              four roles: a rule reader picks out the criteria that restrict medications; a medication agent
                      identifies each product with the lookup tool; one checker per rule, in parallel, applies that
                      rule with the reference tools, and code checks its answer and sends it back once if an alert
                      cannot be traced; code merges the findings and checks every alert again (conmed/verify.py)

Every system returns one entry per line of the medication list: ok, prohibited or needs_review, the criterion, a
reason, and a risk (the model's probability that the medication is prohibited). A fixed rule then decides for the
participant (conmed/rules.py: decide). The team's plain-Python engine is here; conmed/graph.py runs the same agents
as a LangGraph graph.
"""

from __future__ import annotations

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from .criteria import Criteria
from .llm import ChatModel
from .rules import STATUSES, decide, worst
from .runtime import AgentRun, add_usage, final_tool, run_agent
from .tools import ALL_TOOLS, Toolbox, compact
from .trial_facts import TrialFacts
from .verify import BASES, alert_problems, escalation_problems, verify

PROMPT_VERSION = "2026-12-10b"   # the version frozen for the test set; docs/development_log.md has every round
SYSTEMS = ("single_no_tools", "single_tools", "team")
DEFAULT_RISK = {"ok": 0.02, "needs_review": 0.5, "prohibited": 0.9}   # used only when a model gives no risk

SCOPE = """What counts as a medication rule
- A criterion is a medication rule when it excludes people who take, have received or need a kind of medication, \
whatever the reason: a named drug, a drug class, a vaccine, a supplement or a herbal product. The wording varies: \
"receiving chronic systemic steroids", "any condition requiring immunosuppressive therapy" and "neutrophils of at \
least 1.5 without growth factor support within 14 days" all restrict a kind of medication.
- A criterion about a named disease is not a medication rule, even when it mentions how the disease is treated \
("active autoimmune disease that has required systemic treatment", "an infection requiring antibiotics", "an \
arrhythmia requiring medication"). It excludes people who have that disease, not people who take the medication for \
another reason. Nor is a criterion about lab values, procedures or treatments of the cancer a medication rule.
- The test: would the criterion exclude a person who takes this kind of medication for any reason at all? If so, \
that part of it is a medication rule, whatever else the criterion is about.
- A criterion that points to something you were not given ("a prohibited medication", "washout per protocol") cannot \
be applied. It restricts no medication on the list.
"""

TASK = """You review the medication list of a person being screened for a clinical trial. The job is narrow: find the \
medications that the trial's eligibility criteria restrict.

Statuses
- prohibited: a criterion forbids this medication as it is taken. Its name or class, dose, route and timing all fit.
- ok: no criterion restricts it. Most medications on a list are ok.
- needs_review: a person must decide. Use it in two situations only:
  (1) the criterion itself leaves this kind of medication to someone's judgment or approval (the sponsor, the \
investigator, a medical monitor);
  (2) the criterion turns on a dose or a date that the list marks as "not recorded", and the answer depends on it.
  In every other case decide ok or prohibited, and say how sure you are with the risk. needs_review is not a safe \
default: it holds up the screening until a person has looked.

""" + SCOPE + """
How to apply a medication rule
- Judge the medications only. The list gives no diagnoses and never says why a medication is taken. That is how these \
lists are; it is not a missing fact. Do not infer a disease, a lab result or an earlier treatment from a medication.
- Apply the rule as written: its exceptions (drugs, routes and doses that are allowed), its limits (">10 mg" does not \
include 10 mg) and its time window.
- Where a criterion has a specific rule for a kind of drug (a dose limit for corticosteroids, routes that are \
allowed), judge that drug by the specific rule, not by a broader phrase beside it ("or any other immunosuppressive \
therapy").
- Where a rule or an exception depends on why a medication is taken ("NSAIDs for pain are allowed", "except as \
replacement therapy"), assume the usual reason for that product at that dose.
- Count every time window back from the reference date, whatever event the criterion counts from (the first dose, \
registration, enrollment, a screening test): for this participant they all fall on the reference date. A medication \
marked ongoing counts as taken up to that date. A criterion about current use does not cover a medication that was \
stopped, unless the criterion gives a time window.
- Systemic means taken by mouth or by injection into the body. Creams, nasal sprays, inhalers and injections into a \
joint are not systemic.
- Compare corticosteroid doses with a limit only after converting them to prednisone equivalents.
- Classify CYP enzyme and transporter inhibitors and inducers by FDA's table of examples, including the strength \
(strong, moderate or weak).
"""

ANSWER = """For every line of the list give, in this order: the line number; the active ingredient; the criterion id \
that decides (empty if ok); evidence, a few words copied exactly from that criterion (empty if ok); a one-sentence \
reason; the status; and risk, your probability from 0 to 1 that this medication is prohibited."""

SINGLE_NO_TOOLS_PROMPT = TASK + """
You have no reference tools: use what you know about the drugs, including FDA's table of examples.

""" + ANSWER + " Call submit_review once, with every line."

SINGLE_TOOLS_PROMPT = TASK + """
You have reference tools. Use them instead of memory:
- lookup_medication: what a name on the list is (ingredients, route). Use it for brand names and anything unclear.
- drug_facts: the classes of an ingredient and its rows in FDA's table.
- prednisone_equivalent: converts a corticosteroid dose.
- days_before_reference: counts days between a date and the reference date.
You may call several tools at once. When you have what you need, call submit_review by itself.

""" + ANSWER + " Call submit_review once, with every line."

READER_PROMPT = """You prepare a clinical trial for medication review. From the numbered eligibility criteria, pick every \
medication rule. A colleague will then apply each criterion you picked to a participant's list of everyday \
medications. Vaccines, supplements and herbal products count as medications.

""" + SCOPE + """
Do not pick criteria about contraception, pregnancy, allergy to a drug, blood transfusions, oxygen, the ability to \
swallow tablets, or treatments of the cancer (chemotherapy, radiotherapy, immunotherapy, hormonal therapy, cell or \
gene therapy, investigational drugs, other trials). But a medication rule that you leave out is never checked, so \
pick a criterion when any part of it is a medication rule.

For each criterion you pick give:
- criterion: its id;
- restricts: the kind of medication it restricts, in a few words (for example "live vaccines", or "systemic \
corticosteroids above 10 mg of prednisone a day; other immunosuppressants");
- checklist: notes for the colleague. Every exception the criterion names (drugs, routes, doses that are allowed); \
any dose limit, with its direction (above, or at and above); any time window; and whether the criterion leaves \
something to the sponsor's or the investigator's judgment. Keep to what the criterion says.
Call submit_rules once."""

NORMALIZER_PROMPT = """You turn a medication list into clean facts for colleagues who will check it against trial \
rules. For every line, identify the product with lookup_medication (always for brand names, abbreviations and \
anything unclear; pass the words about its form, such as cream or nasal spray). You may look up several lines at once.

Then call submit_medications by itself, with one entry per line:
- ingredients: the active ingredients, named exactly as the lookup names them. If the product could not be \
identified, give the name as written and say so in note.
- route, and systemic: true if taken by mouth or injected into the body; false for creams, nasal sprays, inhalers \
and injections into a joint.
- daily_dose_mg: total milligrams a day for a medication taken every day (dose times doses a day). Use null for \
as-needed, weekly, one-time or non-milligram products, and when the dose is not recorded.
- state: ongoing, stopped, or single_dose (a vaccine or a one-time injection).
- last_dose_date for stopped and single_dose; start_date when the list gives a full date. Use null when not given.
- not_recorded: which of dose, last_dose_date, start_date the list says are not recorded.
Copy facts from the list. Do not judge the medications."""

CHECKER_PROMPT = TASK + """
You are one of several checkers. Each checker applies ONE criterion to the medication list. Yours is given below, \
with a colleague's notes on it. Other checkers have the other criteria, so judge the medications by your criterion \
alone. Another colleague has already identified each product (the table); the list itself is there too, and it wins \
if the two disagree.

First decide whether your criterion is a medication rule (see "What counts as a medication rule"). The colleague who \
picked it may have been wrong. If it is not one, call submit_findings with applies set to false and no findings.

If it is one, use the tools instead of memory: drug_facts for the classes of an ingredient and its rows in FDA's \
table; prednisone_equivalent for corticosteroid doses; days_before_reference for dates. You may call several at once. \
Look up with drug_facts every medication you are going to call prohibited, unless the criterion names that drug.

Then call submit_findings by itself, with applies set to true. List every medication your criterion could concern: \
the ones it prohibits, the ones that need a person, and the ones that look as if it might apply but that are ok (an \
exception, a dose under the limit, a date outside the window, a weaker or different kind of drug). Leave out \
medications the criterion plainly has nothing to do with. For each give, in this order:
- line: the line number;
- evidence: four or more consecutive words copied exactly from the criterion's own text (all of it, if it is \
shorter), never from the colleague's notes;
- the numbers you used, if any: prednisone_mg_per_day, days_before_reference;
- reason: one sentence;
- status;
- basis: for needs_review, discretion (the criterion leaves it to a person; quote those words as the evidence) or \
not_recorded (the list marks a dose or a date that the criterion needs as not recorded); for ok and prohibited, none;
- risk: your probability from 0 to 1 that this criterion prohibits the medication.
Code checks every prohibited and every needs_review finding against the criterion's text, your lookups and the list. \
What it cannot confirm comes back to you once."""

_MED = {"type": "object", "properties": {
    "line": {"type": "integer"},
    "ingredient": {"type": "string"},
    "criterion": {"type": "string", "description": "criterion id such as E6, or empty if ok"},
    "evidence": {"type": "string", "description": "a few words copied exactly from the criterion, or empty if ok"},
    "reason": {"type": "string", "description": "one sentence"},
    "status": {"type": "string", "enum": list(STATUSES)},
    "risk": {"type": "number", "description": "probability from 0 to 1 that this medication is prohibited"},
}, "required": ["line", "ingredient", "criterion", "evidence", "reason", "status", "risk"]}
REVIEW_TOOL = final_tool("submit_review", "Give your review: one entry for every line of the medication list.",
                         {"medications": {"type": "array", "items": _MED}}, ["medications"])
RULES_TOOL = final_tool("submit_rules", "List the criteria that are medication rules.", {"rules": {"type": "array", "items": {
    "type": "object", "properties": {
        "criterion": {"type": "string", "description": "criterion id such as E6"},
        "restricts": {"type": "string", "description": "the kind of medication it restricts, in a few words"},
        "checklist": {"type": "string", "description": "exceptions, dose limit, time window, discretion"}},
    "required": ["criterion", "restricts", "checklist"]}}}, ["rules"])
MEDICATIONS_TOOL = final_tool("submit_medications", "Give the facts of every line of the medication list.", {
    "medications": {"type": "array", "items": {"type": "object", "properties": {
        "line": {"type": "integer"}, "written": {"type": "string"},
        "ingredients": {"type": "array", "items": {"type": "string"}},
        "route": {"type": "string"}, "systemic": {"type": "boolean"},
        "daily_dose_mg": {"type": ["number", "null"]},
        "state": {"type": "string", "enum": ["ongoing", "stopped", "single_dose"]},
        "last_dose_date": {"type": ["string", "null"], "description": "YYYY-MM-DD"},
        "start_date": {"type": ["string", "null"], "description": "YYYY-MM-DD"},
        "not_recorded": {"type": "array", "items": {"type": "string", "enum": ["dose", "last_dose_date", "start_date"]}},
        "note": {"type": "string"}},
        "required": ["line", "written", "ingredients", "route", "systemic", "daily_dose_mg", "state"]}}}, ["medications"])
FINDINGS_TOOL = final_tool("submit_findings", "Give your findings for this one criterion.", {
    "applies": {"type": "boolean", "description": "false if this criterion is not a medication rule; then give no findings"},
    "findings": {"type": "array", "items": {"type": "object", "properties": {
        "line": {"type": "integer"},
        "evidence": {"type": "string", "description": "four or more consecutive words copied exactly from the criterion's own text"},
        "prednisone_mg_per_day": {"type": ["number", "null"]},
        "days_before_reference": {"type": ["integer", "null"]},
        "reason": {"type": "string", "description": "one sentence"},
        "status": {"type": "string", "enum": list(STATUSES)},
        "basis": {"type": "string", "enum": [*BASES, "none"], "description": "for needs_review: discretion or not_recorded; otherwise none"},
        "risk": {"type": "number", "description": "probability from 0 to 1 that this criterion prohibits the medication"}},
        "required": ["line", "evidence", "reason", "status", "risk"]}}}, ["findings"])

# What a checker is told when code sends an answer back, by the check that failed (conmed/verify.py).
ADVICE = {
    "quote": "Give as evidence four or more consecutive words copied from the criterion's own text, not from the colleague's "
             "notes and not in your own words.",
    "lookup": "Look the drug up with drug_facts, then judge it again.",
    "table": "If the criterion asks for a role or a strength that FDA's table does not give this drug, the criterion does "
             "not prohibit it.",
    "route": "If the criterion restricts systemic use only, a product that is not systemic is ok.",
    "numbers": "Compute the number again with prednisone_equivalent or days_before_reference, then judge it again.",
    "basis": "needs_review is for two situations only: the criterion itself leaves the medication to a person (basis "
             "discretion, with those words quoted as the evidence), or the list marks a dose or a date that the criterion "
             "needs as not recorded (basis not_recorded). Otherwise decide ok or prohibited and put your doubt into the risk.",
}


@dataclass
class Review:
    """What a system returns for one participant."""
    medications: list[dict[str, Any]]      # one per line: line, status, criterion, reason, evidence, risk
    decision: str
    calls: int = 0
    lookups: int = 0
    usage: dict[str, int] = field(default_factory=dict)
    seconds: float = 0.0
    detail: dict[str, Any] = field(default_factory=dict)


def trial_header(facts: TrialFacts) -> str:
    return f"Trial: {facts.title} ({facts.nct_id})"


def case_lines(case_text: str) -> list[int]:
    """The line numbers of the medication list in a case."""
    return [int(m.group(1)) for m in re.finditer(r"^(\d+)\. ", case_text, re.M)]


def line_texts(case_text: str) -> dict[int, str]:
    """Each line of the medication list by its number."""
    return {int(m.group(1)): m.group(2) for m in re.finditer(r"^(\d+)\. (.*)$", case_text, re.M)}


def _risk(value: Any, status: str) -> tuple[float, bool]:
    """A risk between 0 and 1, and whether the model gave it."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return DEFAULT_RISK[status], False
    return (min(1.0, max(0.0, number)), True) if number == number else (DEFAULT_RISK[status], False)


def _status(value: Any) -> str:
    text = str(value or "").strip().lower().replace(" ", "_")
    return text if text in STATUSES else "needs_review"   # an unreadable status is sent to a person


# Models sometimes send a number as text, a single name instead of a list, or "E12:" for E12. The shape of an answer
# is read leniently, so that a system is scored on what it said and not on how it typed it.

def _line(value: Any) -> int | None:
    """A line number: 4, 4.0, "4", and also "Line 4" or "4." (one number with words or a mark around it)."""
    number = _number(value)
    if number is None and isinstance(value, str):
        found = re.fullmatch(r"\D*(\d+)\D*", value.strip())
        number = float(found.group(1)) if found else None
    return int(number) if number is not None and number == int(number) else None


def _items(value: Any) -> list[Any]:
    """A list as a model sent it: a list, or the JSON text of one (an array encoded twice)."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    return value if isinstance(value, list) else []


def missing_lines(args: dict[str, Any], key: str, lines: list[int]) -> list[str]:
    """The guardrail on an answer that must have one entry for every line of the list: what to tell the model when
    lines are missing, or nothing. In the second development run one answer of the medication agent came back with
    no usable entry at all, and nothing noticed."""
    given = {_line(item.get("line")) for item in _items(args.get(key)) if isinstance(item, dict)}
    missing = [line for line in lines if line not in given]
    if not missing:
        return []
    return [f"Your answer has no entry for line{'s' if len(missing) > 1 else ''} {', '.join(map(str, missing))} of the "
            f"medication list. Give one entry for every line, {len(lines)} in all, each with its line number."]


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and abs(number) != float("inf") else None


def _flag(value: Any) -> bool:
    return value.strip().lower() in ("true", "yes", "1") if isinstance(value, str) else bool(value)


def _names(value: Any) -> list[str]:
    items = [value] if isinstance(value, str) else (value if isinstance(value, list) else [])
    return [str(item).strip().lower() for item in items if str(item).strip()]


def _criterion_id(value: Any) -> str:
    """'E12', 'e12:' or 'Criterion E-12 (CYP3A)' -> 'E12'; anything without an id -> ''."""
    found = re.search(r"(?<![A-Za-z])([IE])\s*-?\s*(\d+)(?!\d)", str(value or ""), re.I)
    return f"{found.group(1).upper()}{int(found.group(2))}" if found else ""


def clean_review(args: dict[str, Any], lines: list[int]) -> list[dict[str, Any]]:
    """One entry per line of the list, in order. A line the model left out is taken as ok and marked."""
    given: dict[int, dict[str, Any]] = {}
    for item in _items(args.get("medications")):
        line = _line(item.get("line")) if isinstance(item, dict) else None
        if line in lines and line not in given:
            given[line] = item
    out = []
    for line in lines:
        item = given.get(line)
        if item is None:
            out.append({"line": line, "status": "ok", "criterion": "", "reason": "", "evidence": "", "risk": DEFAULT_RISK["ok"],
                        "risk_given": False, "listed": False})
            continue
        status = _status(item.get("status"))
        risk, risk_given = _risk(item.get("risk"), status)
        out.append({"line": line, "status": status, "criterion": _criterion_id(item.get("criterion")) if status != "ok" else "",
                    "reason": str(item.get("reason") or "")[:300], "evidence": str(item.get("evidence") or "")[:300],
                    "ingredient": str(item.get("ingredient") or "")[:80], "risk": risk, "risk_given": risk_given, "listed": True})
    return out


def _review(medications: list[dict[str, Any]], runs: list[AgentRun], seconds: float, detail: dict[str, Any]) -> Review:
    usage: dict[str, int] = {}
    for run in runs:
        usage = add_usage(usage, run.usage)
    return Review(medications, decide([m["status"] for m in medications]), sum(r.calls for r in runs),
                  sum(r.lookups for r in runs), usage, round(seconds, 2), detail)


# --- single agents ------------------------------------------------------------------------------------------------

def review_single(llm: ChatModel, header: str, criteria: Criteria, case: dict[str, Any], with_tools: bool) -> Review:
    start = time.monotonic()
    user = f"{header}\n\n{criteria.numbered()}\n\n{case['text']}"
    toolbox = Toolbox(ALL_TOOLS, case["reference_date"], owner="single") if with_tools else None
    lines = case_lines(case["text"])
    run = run_agent(llm, SINGLE_TOOLS_PROMPT if with_tools else SINGLE_NO_TOOLS_PROMPT, user, toolbox, REVIEW_TOOL,
                    max_steps=8 if with_tools else 2, validate=lambda args: missing_lines(args, "medications", lines))
    medications = clean_review(run.args, lines)
    detail = {"forced": run.forced, "sent_back": len(run.rejected),   # an answer that left lines out goes back once
              "receipts": [compact(r) for r in (toolbox.receipts if toolbox else [])]}
    return _review(medications, [run], time.monotonic() - start, detail)


# --- the team's agents ----------------------------------------------------------------------------------------------

def read_rules(llm: ChatModel, header: str, criteria: Criteria) -> tuple[list[dict[str, str]], AgentRun]:
    """The rule reader: the criteria that are medication rules, each with what it restricts and a checklist."""
    run = run_agent(llm, READER_PROMPT, f"{header}\n\n{criteria.numbered()}", None, RULES_TOOL, max_steps=2)
    known = {c.id.upper(): c.id for c in criteria.all}
    rules, seen = [], set()
    for item in _items(run.args.get("rules")):
        key = known.get(_criterion_id(item.get("criterion"))) if isinstance(item, dict) else None
        if key and key not in seen:
            seen.add(key)
            rules.append({"criterion": key, "restricts": str(item.get("restricts") or "")[:300],
                          "checklist": str(item.get("checklist") or "")[:1200]})
    return rules, run


def normalize(llm: ChatModel, case: dict[str, Any], receipts: list[dict[str, Any]] | None = None
              ) -> tuple[list[dict[str, Any]], AgentRun, list[dict[str, Any]]]:
    """The medication agent: every line as facts, identified with the lookup tool."""
    toolbox = Toolbox(("lookup_medication",), case["reference_date"], receipts=receipts, owner="medication agent")
    lines = case_lines(case["text"])
    run = run_agent(llm, NORMALIZER_PROMPT, case["text"], toolbox, MEDICATIONS_TOOL, max_steps=5,
                    validate=lambda args: missing_lines(args, "medications", lines))   # every line must come back as facts
    meds, seen = [], set()
    for item in _items(run.args.get("medications")):
        line = _line(item.get("line")) if isinstance(item, dict) else None
        if line not in lines or line in seen:
            continue
        seen.add(line)
        meds.append({
            "line": line, "written": str(item.get("written") or "")[:120],
            "ingredients": _names(item.get("ingredients"))[:4],
            "route": str(item.get("route") or "").lower()[:30], "systemic": _flag(item.get("systemic")),
            "daily_dose_mg": _number(item.get("daily_dose_mg")),
            "state": item.get("state") if item.get("state") in ("ongoing", "stopped", "single_dose") else "ongoing",
            "last_dose_date": _iso(item.get("last_dose_date")), "start_date": _iso(item.get("start_date")),
            "not_recorded": [x for x in _names(item.get("not_recorded")) if x in ("dose", "last_dose_date", "start_date")],
            "note": str(item.get("note") or "")[:200]})
    return sorted(meds, key=lambda m: m["line"]), run, toolbox.receipts


def _iso(value: Any) -> str | None:
    from datetime import date

    try:
        return date.fromisoformat(str(value).strip()).isoformat()
    except (TypeError, ValueError):
        return None


def meds_table(meds: list[dict[str, Any]]) -> str:
    """The medication agent's facts as the checkers see them."""
    rows = ["line | written | ingredients | route | systemic | mg a day | state | last dose | start | not recorded"]
    for m in meds:
        rows.append(" | ".join([
            str(m["line"]), m["written"], ", ".join(m["ingredients"]) or "?", m["route"] or "?", "yes" if m["systemic"] else "no",
            "?" if m["daily_dose_mg"] is None else f"{m['daily_dose_mg']:g}", m["state"], m["last_dose_date"] or "-",
            m["start_date"] or "-", ", ".join(m["not_recorded"]) or "-"]))
    return "\n".join(rows)


def checker_message(rule: dict[str, str], criterion_text: str, meds: list[dict[str, Any]], case: dict[str, Any]) -> str:
    """What one checker is given. The criterion stands apart from the rule reader's notes, so that a quote can come
    only from the criterion."""
    notes = "\n".join(part for part in (f"Restricts: {rule['restricts']}" if rule.get("restricts") else "",
                                        f"Checklist: {rule['checklist']}" if rule.get("checklist") else "") if part)
    return (f"YOUR CRITERION (the only text you may quote)\n{rule['criterion']}: {criterion_text}\n\n"
            f"A COLLEAGUE'S NOTES ON IT (a reading aid; the criterion decides; never quote from these)\n{notes or 'none'}\n\n"
            f"THE MEDICATIONS AS IDENTIFIED BY THE MEDICATION AGENT\n{meds_table(meds)}\n\n"
            f"THE LIST\n{case['text']}")


def _applies(args: dict[str, Any]) -> bool:
    value = args.get("applies")
    return not (value is False or str(value).strip().lower() in ("false", "no", "0"))


def clean_findings(args: dict[str, Any], criterion: str, lines: list[int]) -> list[dict[str, Any]]:
    """A checker's answer as findings, one per line at most, read leniently. When the checker says its criterion is
    not a medication rule, only an alert is kept: an alert is never dropped without a look."""
    applies = _applies(args)
    findings, seen = [], set()
    for item in _items(args.get("findings")):
        line = _line(item.get("line")) if isinstance(item, dict) else None
        if line not in lines or line in seen:
            continue
        status = _status(item.get("status"))
        if not applies and status != "prohibited":
            continue
        seen.add(line)
        risk, risk_given = _risk(item.get("risk"), status)
        numbers = {k: _number(item.get(k)) for k in ("prednisone_mg_per_day", "days_before_reference") if _number(item.get(k)) is not None}
        basis = str(item.get("basis") or "").strip().lower().replace(" ", "_")
        findings.append({"line": line, "criterion": criterion, "status": status, "risk": risk, "risk_given": risk_given,
                         "reason": str(item.get("reason") or "")[:300], "evidence": str(item.get("evidence") or "")[:300],
                         "numbers": numbers, "basis": basis if status == "needs_review" and basis in BASES else ""})
    return findings


def check_rule(llm: ChatModel, rule: dict[str, str], criterion_text: str, meds: list[dict[str, Any]], case: dict[str, Any]
               ) -> tuple[list[dict[str, Any]], AgentRun, list[dict[str, Any]], dict[str, Any]]:
    """One checker: apply one criterion to the list, with the reference tools and a guardrail.

    Code checks the checker's answer before it is taken (conmed/verify.py): an alert must carry a quote from the
    criterion and rest on a lookup, and a needs_review must have a basis. What fails goes back once with the reason.
    An alert that the checker then takes back is not cleared: it goes to a person. Returns (findings, the run, the
    lookups, a trace: whether the criterion applies, the first answer, and what became of each finding sent back)."""
    criterion = rule["criterion"]
    toolbox = Toolbox(("drug_facts", "prednisone_equivalent", "days_before_reference"), case["reference_date"],
                      owner=f"checker {criterion}")
    lines, texts = case_lines(case["text"]), line_texts(case["text"])
    facts = {m["line"]: m for m in meds}

    def failed(finding: dict[str, Any]) -> list[tuple[str, str]]:
        if finding["status"] == "prohibited":
            return alert_problems(finding, criterion_text, facts.get(finding["line"], {}), toolbox.receipts, case["reference_date"])
        if finding["status"] == "needs_review":
            return escalation_problems(finding, criterion_text, texts.get(finding["line"], ""))
        return []

    sent_back: dict[int, list[str]] = {}   # line -> the checks that failed in the answer that went back

    def guardrail(args: dict[str, Any]) -> list[str]:
        out = []
        for finding in clean_findings(args, criterion, lines):
            problems = failed(finding)
            if problems:
                sent_back[finding["line"]] = sorted({check for check, _ in problems})
                advice = " ".join(dict.fromkeys(ADVICE[check] for check, _ in problems))
                out.append(f"Line {finding['line']}, {finding['status']}: {'; '.join(what for _, what in problems)}. {advice}")
        return out

    run = run_agent(llm, CHECKER_PROMPT, checker_message(rule, criterion_text, meds, case), toolbox, FINDINGS_TOOL,
                    max_steps=6, validate=guardrail)
    findings = clean_findings(run.args, criterion, lines)
    first = clean_findings(run.rejected[0]["args"], criterion, lines) if run.rejected else findings
    returned = []
    for before in first if run.rejected else []:
        if before["line"] not in sent_back:
            continue
        after = next((f for f in findings if f["line"] == before["line"]), None)
        record = {"criterion": criterion, "line": before["line"], "was": before["status"], "failed": sent_back[before["line"]],
                  "now": after["status"] if after else "ok", "still_failing": bool(after and failed(after))}
        if before["status"] == "prohibited" and record["now"] != "prohibited":
            # The checker took its alert back. Code never clears an alert, so a person looks at this one.
            base = after or before
            kept = {**base, "status": "needs_review", "basis": "", "withdrawn": True,
                    "reason": (base["reason"] + " [Taken back by the checker after the code check; sent to a person.]")[:400]}
            findings = sorted([f for f in findings if f["line"] != before["line"]] + [kept], key=lambda f: f["line"])
            record.update(now="withdrawn", still_failing=False)
        returned.append(record)
    trace = {"criterion": criterion, "applies": _applies(run.args), "first_answer": first, "returned": returned}
    return findings, run, toolbox.receipts, trace


def merge(lines: list[int], findings: list[dict[str, Any]], meds: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One entry per line from the checkers' findings: the strictest status wins and the highest risk is kept. A line
    no checker reported is ok."""
    by_line: dict[int, list[dict[str, Any]]] = {line: [] for line in lines}
    for finding in findings:
        by_line[finding["line"]].append(finding)
    ingredient = {m["line"]: ", ".join(m["ingredients"]) for m in meds}
    out = []
    for line in lines:
        items = by_line[line]
        if not items:
            out.append({"line": line, "status": "ok", "criterion": "", "reason": "", "evidence": "", "ingredient": ingredient.get(line, ""),
                        "risk": DEFAULT_RISK["ok"], "risk_given": False, "listed": False})
            continue
        status = worst([f["status"] for f in items])
        # the same winner whatever order the checkers finished in: highest risk, then criterion id
        top = min((f for f in items if f["status"] == status), key=lambda f: (-f["risk"], f["criterion"]))
        out.append({"line": line, "status": status, "criterion": top["criterion"] if status != "ok" else "", "reason": top["reason"],
                    "evidence": top["evidence"], "ingredient": ingredient.get(line, ""), "risk": max(f["risk"] for f in items),
                    "risk_given": any(f["risk_given"] for f in items), "listed": True, "numbers": top.get("numbers", {}),
                    **({"withdrawn": True} if top.get("withdrawn") else {})})
    return out


def finish_team(case: dict[str, Any], criteria: Criteria, rules: list[dict[str, str]], meds: list[dict[str, Any]],
                findings: list[dict[str, Any]], receipts: list[dict[str, Any]], traces: list[dict[str, Any]] | None = None,
                meds_sent_back: int = 0) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Merge the checkers' findings, check the alerts once more on the merged answer, and keep the trace.

    The trace has the answer at three points: `unchecked`, the checkers' first answers merged, before any code check;
    `first_pass`, after each checker's guardrail; and the final entries, after the gate."""
    order = {rule["criterion"]: n for n, rule in enumerate(rules)}

    def rank(item: dict[str, Any]) -> tuple[int, int]:   # the rule reader's order, never who finished first
        return order.get(item["criterion"], len(order)), item.get("line", 0)

    findings = sorted(findings, key=rank)
    traces = sorted(traces or [], key=rank)
    lines = case_lines(case["text"])
    first_pass = merge(lines, findings, meds)
    unchecked = merge(lines, sorted((f for t in traces for f in t["first_answer"]), key=rank), meds) if traces else first_pass
    final, checks = verify(first_pass, criteria, meds, receipts, case["reference_date"])
    known = {m["line"] for m in meds}
    detail = {"rules": rules, "medications": meds, "findings": findings, "unchecked": [dict(m) for m in unchecked],
              "first_pass": [dict(m) for m in first_pass], "verifier": checks,
              "medication_agent": {"sent_back": meds_sent_back, "lines_missing": [line for line in lines if line not in known]},
              "checkers": [{"criterion": t["criterion"], "applies": t["applies"], "returned": t["returned"]} for t in traces],
              "receipts": [compact(r) for r in receipts]}
    return final, detail


def run_team_plain(llm: ChatModel, header: str, criteria: Criteria, case: dict[str, Any]) -> Review:
    """The team in plain Python: the rule reader and the medication agent in parallel, then one checker per rule in
    parallel, then merge and the gate."""
    start = time.monotonic()
    with ThreadPoolExecutor(max_workers=2) as pool:
        reading = pool.submit(read_rules, llm, header, criteria)
        normalizing = pool.submit(normalize, llm, case)
        (rules, reader_run), (meds, med_run, receipts) = reading.result(), normalizing.result()
    receipts = list(receipts)
    by_id = criteria.by_id()
    findings: list[dict[str, Any]] = []
    traces: list[dict[str, Any]] = []
    runs = [reader_run, med_run]
    if rules:
        with ThreadPoolExecutor(max_workers=min(6, len(rules))) as pool:
            for found, run, used, trace in pool.map(lambda rule: check_rule(llm, rule, by_id[rule["criterion"]].text, meds, case), rules):
                findings += found
                runs.append(run)
                receipts += used
                traces.append(trace)
    medications, detail = finish_team(case, criteria, rules, meds, findings, receipts, traces, len(med_run.rejected))
    return _review(medications, runs, time.monotonic() - start, detail)


def make_reviewer(system: str, llm: ChatModel, engine: str = "plain"):
    """A function (header, criteria, case) -> Review for one of the systems."""
    if system == "single_no_tools":
        return lambda header, criteria, case: review_single(llm, header, criteria, case, with_tools=False)
    if system == "single_tools":
        return lambda header, criteria, case: review_single(llm, header, criteria, case, with_tools=True)
    if system == "team":
        if engine == "langgraph":
            from .graph import run_team_graph

            return lambda header, criteria, case: run_team_graph(llm, header, criteria, case)
        return lambda header, criteria, case: run_team_plain(llm, header, criteria, case)
    raise ValueError(f"unknown system {system!r}; choose from {', '.join(SYSTEMS)}")
