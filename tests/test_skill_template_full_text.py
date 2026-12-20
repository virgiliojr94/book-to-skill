"""The generated SKILL.md must not point at the extraction work directory.

Step 10 removes the work directory (`rm -rf "$WORKDIR"`), so a Supporting Files
line pointing at `<output_text from metadata.json>` would ship a dead link and a
local path from the machine that generated the skill (issue #432). The template
lives in GENERATION.md (Steps 7+ were split out of SKILL.md).
"""
from pathlib import Path

GENERATION = Path(__file__).resolve().parents[1] / "GENERATION.md"


def _step9_template() -> str:
    body = GENERATION.read_text(encoding="utf-8")
    return body.split("## Step 9 — Generate the master SKILL.md", 1)[1].split("## Step 9.5", 1)[0]


def test_template_does_not_reference_the_work_directory():
    template = _step9_template()
    assert "output_text" not in template
    assert "full_text.txt" not in template
    assert "Full text:" not in template


def test_step10_still_removes_the_work_directory():
    # The template change is only safe because the workdir is always deleted;
    # if that ever stops being true, this pairing should be revisited.
    body = GENERATION.read_text(encoding="utf-8")
    step10 = body.split("## Step 10", 1)[1].split("\n## ", 1)[0]
    assert 'rm -rf "$WORKDIR"' in step10
