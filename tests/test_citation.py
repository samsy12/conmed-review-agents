"""The citation file that GitHub and Zenodo read."""

import re
from pathlib import Path

ROOT = Path(__file__).parent.parent


def test_the_citation_file_names_this_version_and_has_what_the_format_requires():
    text = (ROOT / "CITATION.cff").read_text(encoding="utf-8")
    top = {m.group(1) for m in re.finditer(r"^([a-z-]+):", text, flags=re.M)}
    assert {"cff-version", "message", "title", "authors"} <= top           # required by the Citation File Format 1.2.0
    assert {"type", "version", "license", "abstract", "keywords", "repository-code"} <= top
    version = re.search(r'^version: "([^"]+)"$', text, flags=re.M).group(1)
    assert version == (ROOT / "VERSION").read_text().strip()
    assert re.search(r"^cff-version: 1\.2\.0$", text, flags=re.M) and re.search(r"^license: MIT$", text, flags=re.M)
    assert "MIT License" in (ROOT / "LICENSE").read_text()
    assert re.search(r"^  - family-names: \S+\n    given-names: \S+$", text, flags=re.M)
    assert "\t" not in text and "@" not in text                           # YAML takes no tabs; no e-mail address goes in


def test_only_one_file_describes_the_software_for_zenodo():
    """Zenodo reads .zenodo.json and then ignores CITATION.cff, so two files would drift apart."""
    assert not (ROOT / ".zenodo.json").exists()


def test_the_numbers_in_the_abstract_are_the_readmes():
    text = " ".join((ROOT / "CITATION.cff").read_text(encoding="utf-8").split())
    readme = " ".join((ROOT / "README.md").read_text(encoding="utf-8").split())
    assert "336 lists from 20 trials" in text and "decided 335 lists as the answer key has them, one agent without tools 332, and the team 309" in text
    assert "one agent with lookup tools decided 335 lists" in readme and "one agent without tools 332, and the team 309" in readme
