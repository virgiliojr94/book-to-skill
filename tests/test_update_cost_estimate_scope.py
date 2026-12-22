from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent


def test_cost_estimate_is_scoped_to_full_conversion_only():
    skill = (ROOT / "SKILL.md").read_text()
    generation = (ROOT / "GENERATION.md").read_text()
    section = skill.split("## Step 2.5 — Pre-flight cost estimate", 1)[1].split("\n## ", 1)[0]

    assert "Estimated token cost (Full Conversion):" in section
    assert "Output (skill files generated):" in section
    assert "Files to be generated:" in section
    assert "Proceed with Full Conversion?" in section
    assert "Full Conversion / Update" not in section
    assert "generated/updated" not in section

    # The wording correction must not add Step 2.5 to the Update/Fold-in flow.
    assert "Mode 4 does not pass through Step 2.5" in skill
    assert "Mode 4\n    skips Step 2.5 entirely" in generation
