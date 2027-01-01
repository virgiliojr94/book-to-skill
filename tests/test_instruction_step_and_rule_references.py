"""Internal references in SKILL.md / GENERATION.md point at the steps and rules they mean (#438).

`SKILL.md`'s Mode 1 and Mode 3 actions used to stop the run at Step 9, while
`GENERATION.md` continues through Step 9.5, Step 9.5b and Step 10 (Step 11 is
optional), so an agent reading the mode action could report success before the
security scan, grounding check, cleanup and report. `GENERATION.md`'s symlink
skip note pointed at Step 5 rules 3-4, which name the Hermes install and the
host-private root, while the block it guards is skipped for a host-private or
project-local root (rules 4-5).
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL = (ROOT / "SKILL.md").read_text(encoding="utf-8")
GENERATION = (ROOT / "GENERATION.md").read_text(encoding="utf-8")


def _selection_rules() -> list[str]:
    """Every numbered line in the `Selection rules:` block, in document order."""
    assert SKILL.count("Selection rules:") == 1, (
        "expected exactly one `Selection rules:` block"
    )
    rules: list[str] = []
    for raw in SKILL.split("Selection rules:", 1)[1].splitlines():
        line = raw.strip()
        if not line:
            continue
        if re.match(r"^\d+\.\s", line):
            rules.append(line)
            continue
        break
    return rules


def _mode_action(heading: str) -> str:
    """The `**Action:**` line of the mode section that starts with `heading`."""
    section = SKILL.split(heading, 1)[1].split("\n### ", 1)[0]
    actions = [line for line in section.splitlines() if line.startswith("**Action:**")]
    assert len(actions) == 1, (
        f"expected one Action line under {heading!r}, got {actions!r}"
    )
    return actions[0]


def test_full_conversion_and_prior_analysis_modes_include_step_10():
    assert "**Action:** Run all steps below (Steps 0–10)" == _mode_action(
        "### 1. Full Conversion (Default)"
    )
    assert (
        "**Action:** Skip Steps 0–3, use the provided analysis as input, run Steps 4–10"
        == (_mode_action("### 3. Generate from Prior Analysis"))
    )
    # Step 10 is the cleanup and report; Step 9.5 / 9.5b sit between them, and
    # Step 11 stays out of the range because it is optional and offered by Step 10.
    assert "## Step 9.5 — " in GENERATION
    assert "## Step 9.5b — " in GENERATION
    assert "## Step 10 — " in GENERATION
    assert (
        "## Step 11 — " in GENERATION
        and "(optional)" in GENERATION.split("## Step 11", 1)[1].splitlines()[0]
    )
    assert "Steps 0–9" not in SKILL
    assert "Steps 4–9" not in SKILL


def test_symlink_skip_note_names_the_host_private_and_project_local_rules():
    note = next(
        line
        for line in GENERATION.splitlines()
        if "Skip this when the user chose" in line
    )
    match = re.search(r"Step 5, rules (\d+)-(\d+)", note)
    assert match, f"symlink skip note no longer names its Step 5 rules: {note!r}"
    first, last = int(match.group(1)), int(match.group(2))
    assert (first, last) == (4, 5), note
    assert "rules 3-4" not in GENERATION

    rules = _selection_rules()
    assert "skip the symlink" in rules[first - 1], (
        "rule 4 must be the host-private rule"
    )
    assert "host-private" in rules[first - 1]
    assert "project-local output" in rules[last - 1], (
        "rule 5 must be the project-local rule"
    )
