"""Structured facts from a raw ClinicalTrials.gov v2 study record (the trial header the agents see, and the NCT id)."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any



def pretty_status(value: str) -> str:
    return value.replace("_", " ").capitalize() if value else "Unknown"


def pretty_phase(value: str) -> str:
    special = {"NA": "Not applicable", "EARLY_PHASE1": "Early phase 1"}
    if value in special:
        return special[value]
    if value.startswith("PHASE"):
        return "Phase " + value[len("PHASE"):]
    return value


def _get(data: Any, *path: str, default: Any = None) -> Any:
    for key in path:
        if not isinstance(data, dict):
            return default
        data = data.get(key)
    return default if data is None else data


def _squash(text: str) -> str:
    return " ".join((text or "").split())


@dataclass
class TrialFacts:
    nct_id: str
    title: str
    conditions: list[str]
    interventions: list[dict[str, str]]  # {"type": ..., "name": ...}
    phases: list[str]  # raw codes, e.g. ["PHASE2"]
    status: str  # raw code, e.g. "RECRUITING"
    study_type: str
    enrollment: int | None
    enrollment_type: str
    sex: str  # ALL, MALE or FEMALE
    min_age: str
    max_age: str
    healthy_volunteers: bool | None
    primary_outcomes: list[dict[str, str]]  # {"measure": ..., "time_frame": ...}
    locations: list[dict[str, str]]  # {"facility", "city", "state", "country"}
    sponsor: str
    start_date: str
    primary_completion_date: str
    brief_summary: str
    detailed_description: str
    eligibility_criteria: str
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def url(self) -> str:
        return f"https://clinicaltrials.gov/study/{self.nct_id}"

    @property
    def phase_numbers(self) -> set[str]:
        """'PHASE1' and 'EARLY_PHASE1' -> '1'. Empty for 'NA' or no phase."""
        return {m.group(1) for p in self.phases if (m := re.search(r"PHASE(\d)", p))}

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def extract_facts(study: dict[str, Any]) -> TrialFacts:
    ps = study.get("protocolSection", {}) if isinstance(study, dict) else {}
    elig = _get(ps, "eligibilityModule", default={}) or {}
    return TrialFacts(
        nct_id=_get(ps, "identificationModule", "nctId", default=""),
        title=_squash(_get(ps, "identificationModule", "briefTitle", default="")),
        conditions=list(_get(ps, "conditionsModule", "conditions", default=[]) or []),
        interventions=[
            {"type": i.get("type", ""), "name": i.get("name", "")}
            for i in _get(ps, "armsInterventionsModule", "interventions", default=[]) or []
            if isinstance(i, dict) and i.get("name")
        ],
        phases=list(_get(ps, "designModule", "phases", default=[]) or []),
        status=_get(ps, "statusModule", "overallStatus", default="UNKNOWN"),
        study_type=_get(ps, "designModule", "studyType", default=""),
        enrollment=_get(ps, "designModule", "enrollmentInfo", "count"),
        enrollment_type=_get(ps, "designModule", "enrollmentInfo", "type", default=""),
        sex=elig.get("sex", "ALL") or "ALL",
        min_age=elig.get("minimumAge", "") or "",
        max_age=elig.get("maximumAge", "") or "",
        healthy_volunteers=elig.get("healthyVolunteers"),
        primary_outcomes=[
            {"measure": _squash(o.get("measure", "")), "time_frame": _squash(o.get("timeFrame", ""))}
            for o in _get(ps, "outcomesModule", "primaryOutcomes", default=[]) or []
            if isinstance(o, dict)
        ],
        locations=[
            {k: loc.get(k, "") for k in ("facility", "city", "state", "country")}
            for loc in _get(ps, "contactsLocationsModule", "locations", default=[]) or []
            if isinstance(loc, dict)
        ],
        sponsor=_get(ps, "sponsorCollaboratorsModule", "leadSponsor", "name", default=""),
        start_date=_get(ps, "statusModule", "startDateStruct", "date", default=""),
        primary_completion_date=_get(ps, "statusModule", "primaryCompletionDateStruct", "date", default=""),
        brief_summary=_squash(_get(ps, "descriptionModule", "briefSummary", default="")),
        detailed_description=_squash(_get(ps, "descriptionModule", "detailedDescription", default="")),
        eligibility_criteria=(elig.get("eligibilityCriteria") or "").strip(),
    )
