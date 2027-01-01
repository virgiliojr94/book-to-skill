"""A fresh checkout must expose only the repository's root skill."""

from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
FIXTURE = REPO / "docs" / "articles" / "fixtures" / "fidelity-gate"


def test_only_root_skill_md_is_discoverable():
    skill_files = sorted(
        path.relative_to(REPO).as_posix()
        for path in REPO.rglob("SKILL.md")
        if ".git" not in path.parts
    )
    assert skill_files == ["SKILL.md"]


def test_fidelity_gate_fixture_is_kept_as_non_skill_file():
    fixture_skill = FIXTURE / "skill" / "SKILL.md.fixture"
    assert fixture_skill.is_file()
    assert "name: synthetic-net" in fixture_skill.read_text(encoding="utf-8")

    runner = (FIXTURE / "run.sh").read_text(encoding="utf-8")
    assert 'cp skill/SKILL.md.fixture "$workdir/SKILL.md"' in runner
    assert 'ground_check.py" "$workdir"' in runner