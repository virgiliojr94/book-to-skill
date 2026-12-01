"""The generated SKILL.md template points the agent at the extracted full text,
so the skill works as an index into the real book. The template lives in
GENERATION.md (Steps 7+ were split out of SKILL.md)."""
from pathlib import Path

GENERATION = Path(__file__).resolve().parents[1] / "GENERATION.md"


def test_template_points_to_full_text():
    body = GENERATION.read_text(encoding="utf-8")
    template = body.split("## Step 9 — Generate the master SKILL.md", 1)[1].split("## Step 9.5", 1)[0]
    assert "<output_text from metadata.json>" in template
    assert "grep" in template
