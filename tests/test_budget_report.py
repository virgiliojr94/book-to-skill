"""Offline generated-skill context-budget report (#449)."""

import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tools import discovery_tax as dt


@pytest.fixture(autouse=True)
def no_tiktoken(monkeypatch):
    monkeypatch.setitem(sys.modules, "tiktoken", None)


def make_skill(root: Path, body: str = "word " * 20) -> Path:
    root.mkdir()
    (root / "SKILL.md").write_text(
        "---\nname: fixture\ndescription: A deterministic fixture.\n---\n" + body,
        encoding="utf-8",
    )
    return root


def row(report: dict, path: str) -> dict:
    return next(item for item in report["files"] if item["path"] == path)


def count(item: dict, method: str = "estimate:extractor") -> int:
    return next(
        entry["tokens"] for entry in item["counts"] if entry["method"] == method
    )


@pytest.mark.parametrize(
    ("path", "limit", "operator"),
    [
        ("SKILL.md#body", 4000, "<"),
        ("glossary.md", 1500, "≤"),
        ("patterns.md", 2000, "≤"),
        ("cheatsheet.md", 1200, "≤"),
    ],
)
def test_limit_classifier_boundaries(path, limit, operator):
    budget = dt.BUDGETS[path]
    assert budget["operator"] == operator
    assert dt.classify_limit(limit - 1, budget) == "within"
    expected = "over" if operator == "<" else "within"
    assert dt.classify_limit(limit, budget) == expected
    assert dt.classify_limit(limit + 1, budget) == "over"


@pytest.mark.parametrize(
    ("path", "words", "cjk", "expected"),
    [
        ("SKILL.md#body", 2999, 1, "within"),
        ("SKILL.md#body", 3000, 0, "over"),
        ("SKILL.md#body", 3001, 0, "over"),
        ("glossary.md", 1124, 1, "within"),
        ("glossary.md", 1125, 0, "within"),
        ("glossary.md", 1126, 0, "over"),
        ("patterns.md", 1499, 1, "within"),
        ("patterns.md", 1500, 0, "within"),
        ("patterns.md", 1501, 0, "over"),
        ("cheatsheet.md", 899, 1, "within"),
        ("cheatsheet.md", 900, 0, "within"),
        ("cheatsheet.md", 901, 0, "over"),
    ],
)
def test_file_limit_boundaries(tmp_path, path, words, cjk, expected):
    root = make_skill(
        tmp_path / "skill",
        "" if path != "SKILL.md#body" else "word " * words + "中" * cjk,
    )
    if path != "SKILL.md#body":
        (root / path).write_text("word " * words + "中" * cjk, encoding="utf-8")
    item = row(dt.build_budget_report(root), path)
    assert item["status"] == expected
    assert item["budget"]["source_line"] == dt.BUDGETS[path]["source_line"]


def test_totals_targets_divergence_and_cjk(tmp_path):
    root = make_skill(tmp_path / "skill", "中文段落。" * 100)
    chapters = root / "chapters"
    chapters.mkdir()
    (chapters / "ch01-code.md").write_text(
        "```py\n" + "x = 1\n" * 500 + "```\n", encoding="utf-8"
    )
    (chapters / "ch02-long.md").write_text("word " * 2625, encoding="utf-8")
    report = dt.build_budget_report(root, book_type="technical", depth="study")
    assert row(report, "chapters/ch02-long.md")["status"] == "above-target"
    assert row(report, "chapters/ch02-long.md")["status"] != "over"
    assert row(report, "chapters/ch01-code.md")["divergence"] is True
    body = row(report, "SKILL.md#body")
    assert count(body) == dt.estimate_tokens("中文段落。" * 100)
    assert report["totals"]["whole-pack"]["counts"][0]["tokens"] == (
        report["totals"]["resident"]["counts"][0]["tokens"]
        + report["totals"]["on-demand"]["counts"][0]["tokens"]
    )


def test_absent_description_symlink_read_only_and_determinism(tmp_path):
    root = make_skill(
        tmp_path / "skill", "## Core Frameworks & Mental Models\n\nidea\n\n## Next\n"
    )
    description = "long description " * 50
    (root / "SKILL.md").write_text(
        "---\nname: fixture\ndescription: >-\n  "
        + description
        + "\n---\n"
        + (root / "SKILL.md").read_text(encoding="utf-8").split("---\n", 2)[-1],
        encoding="utf-8",
    )
    outside = tmp_path / "outside.md"
    outside.write_text("secret", encoding="utf-8")
    chapters = root / "chapters"
    chapters.mkdir()
    (chapters / "link.md").symlink_to(outside)
    before = {
        p: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in root.rglob("*")
        if p.is_file() and not p.is_symlink()
    }
    first = dt.build_budget_report(root)
    second = dt.build_budget_report(root)
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)
    assert row(first, "glossary.md")["status"] == "absent"
    assert row(first, "chapters/*.md")["status"] == "absent"
    assert row(first, "SKILL.md#description")["role"] == "resident"
    assert count(row(first, "SKILL.md#description")) > count(
        row(first, "SKILL.md#body")
    )
    assert row(first, "SKILL.md#core-frameworks")["status"] == "noted"
    assert first["skipped"] == ["chapters/link.md"]
    after = {
        p: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in root.rglob("*")
        if p.is_file() and not p.is_symlink()
    }
    assert before == after
    assert not list(root.rglob("__pycache__"))


def test_optional_tokenizer_never_changes_status_or_labels(tmp_path, monkeypatch):
    root = make_skill(tmp_path / "skill")
    (root / "patterns.md").write_text("word " * 1501, encoding="utf-8")
    unavailable = dt.build_budget_report(root)
    encoding = SimpleNamespace(encode=lambda text: list(text.split()))
    monkeypatch.setitem(
        sys.modules, "tiktoken", SimpleNamespace(get_encoding=lambda name: encoding)
    )
    available = dt.build_budget_report(root)
    assert [f["status"] for f in unavailable["files"]] == [
        f["status"] for f in available["files"]
    ]
    tokenizer = next(
        c
        for c in row(unavailable, "patterns.md")["counts"]
        if c["method"].startswith("tokenizer:")
    )
    assert tokenizer["status"] == "unavailable" and tokenizer["tokens"] is None

    def assert_labels(value):
        if isinstance(value, dict):
            if "tokens" in value:
                assert value.get("method")
            for child in value.values():
                assert_labels(child)
        elif isinstance(value, list):
            for child in value:
                assert_labels(child)

    assert_labels(available)


def test_generation_contract_matches_constant_table():
    lines = (
        (Path(__file__).parent.parent / "GENERATION.md")
        .read_text(encoding="utf-8")
        .splitlines()
    )
    for path, phrase in {
        "SKILL.md#body": "under 4,000 tokens",
        "glossary.md": "Max 1,500 tokens",
        "patterns.md": "Max 2,000 tokens",
        "cheatsheet.md": "Max 1,200 tokens",
    }.items():
        assert phrase in lines[dt.BUDGETS[path]["source_line"] - 1]
    fold_in = [line for line in lines if "Append the new patterns" in line]
    assert len(fold_in) == 1 and "max 2,000 tokens" in fold_in[0]
    assert not any("2,500 tokens" in line for line in lines)


def test_cli_is_advisory_and_full_text_is_conditional(tmp_path, monkeypatch, capsys):
    root = make_skill(tmp_path / "skill")
    (root / "cheatsheet.md").write_text("word " * 1050, encoding="utf-8")
    monkeypatch.setattr(
        sys,
        "argv",
        ["discovery_tax.py", "--budget-report", "--skill-dir", str(root), "--json"],
    )
    assert dt.main() == 0
    report = json.loads(capsys.readouterr().out)
    assert row(report, "cheatsheet.md")["status"] == "over"
    monkeypatch.setattr(sys, "argv", ["discovery_tax.py"])
    with pytest.raises(SystemExit) as exc:
        dt.main()
    assert exc.value.code == 2
    assert (
        "the following arguments are required: --full-text" in capsys.readouterr().err
    )
