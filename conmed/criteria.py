"""Split a ClinicalTrials.gov eligibility text into numbered inclusion and exclusion criteria.

The registry text is loosely formatted Markdown: "Inclusion Criteria:" and "Exclusion Criteria:" headers, top-level
items marked with "*", "-", "•" or numbers, and nested items indented under them. Each top-level item, with its
nested items, becomes one criterion, so "adequate organ function: hemoglobin >= 10 ...; platelets >= 100,000" stays
one criterion. Lines before the first item of a section (such as "Patients must meet all of the following") are
dropped.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# A header line: optional Markdown ("#", "**" or a bullet), up to three words such as "Key" or "Medical", then
# "inclusion criteria" or "exclusion criteria" and whatever follows on the line.
_HEADER_RE = re.compile(r"^\s*(?P<mark>#+\s*|\*\*\s*|[*\-•]\s+)?(?P<prefix>(?:[\w/&-]+\s+){0,3}?)"
                        r"(?P<kind>inclusion|exclusion)\s+criteria\b(?P<rest>.*)$", re.I)
_ITEM_RE = re.compile(r"^(\s*)(?:[*\-•]|\d{1,2}[.)]|[a-zA-Z][.)])\s+(.*)$")
_ESCAPED_RE = re.compile(r"\\([\[\]()<>*_#\-+.!|`{}~])")  # Markdown escapes such as \> and \[
# A header after the end of a sentence on the same line ("... cancer. Exclusion criteria: ...") starts a new line.
_INLINE_HEADER_RE = re.compile(r"(?<=[.;)])[ \t]+((?:inclusion|exclusion)\s+criteria\s*:)", re.I)
# Text after a header that introduces the list rather than stating a criterion.
_PREAMBLE_RE = re.compile(r"^\(.*\)\.?$|:$|\b(?:all|any|each|one|both)\s+of\s+the\s+following\b|^(?:none|n/?a)\.?$", re.I)


@dataclass
class Criterion:
    id: str  # I1, I2, ... or E1, E2, ...
    kind: str  # "inclusion" or "exclusion"
    text: str


@dataclass
class Criteria:
    inclusion: list[Criterion] = field(default_factory=list)
    exclusion: list[Criterion] = field(default_factory=list)
    # True when inclusion and exclusion sections alternate more than once, as when a record lists separate criteria
    # for several sub-studies. Such a record has no single eligibility answer, so the matching study leaves it out.
    several_sets: bool = False

    @property
    def all(self) -> list[Criterion]:
        return self.inclusion + self.exclusion

    def by_id(self) -> dict[str, Criterion]:
        return {c.id: c for c in self.all}

    def numbered(self) -> str:
        """The criteria as the screeners see them, one per line."""
        lines = ["Inclusion criteria (each must be true):"]
        lines += [f"{c.id}: {c.text}" for c in self.inclusion] or ["(none listed)"]
        lines += ["", "Exclusion criteria (each must be false):"]
        lines += [f"{c.id}: {c.text}" for c in self.exclusion] or ["(none listed)"]
        return "\n".join(lines)

    def to_dict(self) -> dict:
        return {"inclusion": [c.__dict__ for c in self.inclusion], "exclusion": [c.__dict__ for c in self.exclusion]}

    @classmethod
    def from_dict(cls, data: dict) -> "Criteria":
        return cls([Criterion(**c) for c in data.get("inclusion", [])], [Criterion(**c) for c in data.get("exclusion", [])])


def _clean(text: str) -> str:
    text = _ESCAPED_RE.sub(r"\1", text)
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    return re.sub(r"\s+", " ", text).strip(" ;")


def _items(lines: list[str]) -> list[str]:
    """Top-level items of one section, with nested items folded in."""
    marked = [(len(m.group(1).expandtabs(4)), m.group(2)) for m in (_ITEM_RE.match(line) for line in lines) if m]
    if not marked:  # no list markers: one criterion per paragraph
        paragraphs = re.split(r"\n\s*\n", "\n".join(lines))
        return [_clean(p) for p in paragraphs if _clean(p) and not _clean(p).endswith(":")]
    top = min(indent for indent, _ in marked)
    items: list[list[str]] = []
    open_head = False  # the last item ends with ":", so the unmarked paragraphs after it are its details
    for line in lines:
        match = _ITEM_RE.match(line)
        if match and len(match.group(1).expandtabs(4)) <= top:
            items.append([match.group(2)])
            open_head = _clean(match.group(2)).endswith(":")
        elif match and items:  # a nested item belongs to the item above it
            items[-1].append(match.group(2))
        elif items and line.strip() and (line[:1].isspace() or open_head):  # a continuation line
            items[-1].append(line.strip())
    out = []
    for parts in items:
        head, rest = parts[0], [p for p in parts[1:] if _clean(p)]
        text = _clean(head) if not rest else _clean(head).rstrip(":") + ": " + "; ".join(_clean(p) for p in rest)
        if text:
            out.append(text)
    return out


def _header(line: str) -> tuple[str, str] | None:
    """(kind, text after the header) when the line is a section header, else None.

    "Inclusion Criteria:", "**Key Exclusion Criteria:**", "Psychiatric Exclusion Criteria:" and "Inclusion criteria
    for the main study" are headers. "* Exclusion criteria for the use of ICG include a history of anaphylaxis" is a
    criterion that happens to start with the same words, and "Patients who meet inclusion criteria will be enrolled"
    is a sentence.
    """
    match = _HEADER_RE.match(line)
    if not match:
        return None
    kind, rest = match.group("kind").lower(), match.group("rest").strip(" *")
    if not rest or rest.startswith(":"):
        return kind, rest[1:].strip(" *")
    qualifier, colon, after = rest.partition(":")
    short = len(qualifier.split()) <= 6
    bulleted = (match.group("mark") or "").strip() in ("*", "-", "•")
    if colon and short:  # "Inclusion criteria for the main study: ..."
        return kind, after.strip(" *")
    if short and not bulleted and not match.group("prefix").strip():  # "Inclusion criteria for Part A"
        return kind, ""
    return None


def parse_criteria(text: str) -> Criteria:
    sections: dict[str, list[str]] = {"inclusion": [], "exclusion": []}
    current: str | None = None
    kinds: list[str] = []
    text = _INLINE_HEADER_RE.sub(r"\n\1", text or "")
    for line in text.splitlines():
        header = _header(line)
        if header:
            current, rest = header
            if not kinds or kinds[-1] != current:
                kinds.append(current)
            if rest and not _PREAMBLE_RE.search(_clean(rest)):  # "Inclusion criteria: any man aged 18 or older"
                sections[current].append(f"* {rest}")
            continue
        if current:
            sections[current].append(line)
    if not any(sections.values()) and text and text.strip():  # no headers at all: treat as inclusion
        sections["inclusion"] = text.splitlines()
    criteria = Criteria(several_sets=len(kinds) > 2)
    for kind, prefix, bucket in (("inclusion", "I", criteria.inclusion), ("exclusion", "E", criteria.exclusion)):
        for n, item in enumerate(_items(sections[kind]), start=1):
            bucket.append(Criterion(f"{prefix}{n}", kind, item))
    return criteria


def eligibility_text(study: dict) -> str:
    return (study.get("protocolSection", {}).get("eligibilityModule", {}) or {}).get("eligibilityCriteria", "") or ""
