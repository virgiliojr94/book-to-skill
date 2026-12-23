"""
Tests for `discovery_tax.py --budget-report`: an offline, read-only, advisory
report of a generated skill's size against the budgets in GENERATION.md.

Every fixture is synthetic and built in tmp_path; no book text is used. Token
statuses come from the extractor's deterministic estimate_tokens(), so the
tests do not depend on whether tiktoken is installed.
"""

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import types
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO / "tools"
sys.path.insert(0, str(REPO))
spec = importlib.util.spec_from_file_location("discovery_tax_budget", TOOLS_DIR / "discovery_tax.py")
dt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dt)

from book_to_skill.utils import estimate_tokens  # noqa: E402

METHOD_LABELS = {"estimate:extractor", "estimate:chars/4", "tokenizer:tiktoken/cl100k_base"}

VOCAB = (
    "retry budget circuit breaker queue latency backoff quorum replica lease "
    "timeout jitter shed load signal error window threshold policy owner"
).split()


def words(n: int, offset: int = 0) -> str:
    return " ".join(VOCAB[(offset + i) % len(VOCAB)] for i in range(n))


def frontmatter(description: str = "Synthetic knowledge base for budget tests.") -> str:
    return f'---\nname: synth-skill\ndescription: "{description}"\n---\n'


def skill_body(core_words: int = 900, topic_words: int = 300) -> str:
    rows = "\n".join(
        f"| [ch{i:02d}](chapters/ch{i:02d}-topic-{i}.md) | Topic {i} | Rule {i}, Pattern {i} |"
        for i in range(1, 7)
    )
    return (
        "\n# Synthetic Title\n**Author**: Nobody | **Chapters**: 6\n\n"
        "## How to Use This Skill\n\n" + words(60) + "\n\n"
        "## Core Frameworks & Mental Models\n\n" + words(core_words, 3) + "\n\n"
        "## Chapter Index\n\n| # | Title | Key Frameworks |\n|---|---|---|\n" + rows + "\n\n"
        "## Topic Index\n\n" + words(topic_words, 5) + "\n\n"
        "## Scope & Limits\n\n" + words(40, 7) + "\n"
    )


def make_skill(root: Path, *, glossary=600, patterns=900, cheatsheet=500, chapter_words=800,
               chapters=6, with_glossary=True, with_chapters=True) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "SKILL.md").write_text(frontmatter() + skill_body(), encoding="utf-8")
    if with_glossary:
        lines = "\n".join(f"**Term{i}** — {words(8, i)} (Ch {i % 6 + 1})" for i in range(glossary // 10))
        (root / "glossary.md").write_text("# Glossary\n\n" + lines + "\n", encoding="utf-8")
    (root / "patterns.md").write_text("# Patterns\n\n## Bounded Retry\n" + words(patterns) + "\n", encoding="utf-8")
    (root / "cheatsheet.md").write_text(
        "# Cheatsheet\n\n| When | Do | Because |\n|---|---|---|\n" + words(cheatsheet, 2) + "\n", encoding="utf-8")
    if with_chapters:
        ch = root / "chapters"
        ch.mkdir(exist_ok=True)
        for i in range(1, chapters + 1):
            (ch / f"ch{i:02d}-topic-{i}.md").write_text(
                f"# Chapter {i}: Topic {i}\n\n## Core Idea\n" + words(chapter_words, i) + "\n", encoding="utf-8")
    return root


def entry(report: dict, path: str) -> dict:
    matches = [f for f in report["files"] if f["path"] == path]
    assert len(matches) == 1, (path, [f["path"] for f in report["files"]])
    return matches[0]


@pytest.fixture
def no_tiktoken(monkeypatch):
    monkeypatch.setitem(sys.modules, "tiktoken", None)


@pytest.fixture
def stub_tiktoken(monkeypatch):
    class FakeEncoding:
        def encode(self, text):
            return text.split()

    fake = types.ModuleType("tiktoken")
    fake.get_encoding = lambda name: FakeEncoding()
    monkeypatch.setitem(sys.modules, "tiktoken", fake)


def run_main(argv, capsys):
    old = sys.argv
    sys.argv = ["discovery_tax.py", *argv]
    try:
        code = dt.main()
    finally:
        sys.argv = old
    captured = capsys.readouterr()
    return code, captured.out, captured.err


# ---------------------------------------------------------------- limits table

def test_limit_contracts_match_the_maintainer_decision():
    assert dt.LIMITS["SKILL.md"]["value"] == 4000 and dt.LIMITS["SKILL.md"]["op"] == "<"
    assert dt.LIMITS["glossary.md"]["value"] == 1500 and dt.LIMITS["glossary.md"]["op"] == "<="
    assert dt.LIMITS["patterns.md"]["value"] == 2000 and dt.LIMITS["patterns.md"]["op"] == "<="
    assert dt.LIMITS["cheatsheet.md"]["value"] == 1200 and dt.LIMITS["cheatsheet.md"]["op"] == "<="


# ------------------------------------------------------------ boundary: unit

@pytest.mark.parametrize(
    "name,count,expected",
    [
        ("SKILL.md", 3999, "within"), ("SKILL.md", 4000, "over"), ("SKILL.md", 4001, "over"),
        ("patterns.md", 1999, "within"), ("patterns.md", 2000, "within"), ("patterns.md", 2001, "over"),
        ("glossary.md", 1499, "within"), ("glossary.md", 1500, "within"), ("glossary.md", 1501, "over"),
        ("cheatsheet.md", 1199, "within"), ("cheatsheet.md", 1200, "within"), ("cheatsheet.md", 1201, "over"),
    ],
)
def test_classifier_boundaries(name, count, expected):
    limit = dt.LIMITS[name]
    assert dt.classify_limit(count, limit["value"], limit["op"]) == expected


# ------------------------------------------------------------ boundary: files

# estimate_tokens() truncates words/0.75, so limit-1 needs one CJK character.
BOUNDARY_TEXT = {
    1199: words(899) + " 字", 1200: words(900), 1201: words(901),
    1499: words(1124) + " 字", 1500: words(1125), 1501: words(1126),
    1999: words(1499) + " 字", 2000: words(1500), 2001: words(1501),
    3999: words(2999) + " 字", 4000: words(3000), 4001: words(3001),
}


@pytest.mark.parametrize("count", sorted(BOUNDARY_TEXT))
def test_boundary_text_hits_the_exact_estimate(count):
    assert estimate_tokens(BOUNDARY_TEXT[count]) == count


@pytest.mark.parametrize(
    "name,count,expected",
    [
        ("patterns.md", 1999, "within"), ("patterns.md", 2000, "within"), ("patterns.md", 2001, "over"),
        ("glossary.md", 1499, "within"), ("glossary.md", 1500, "within"), ("glossary.md", 1501, "over"),
        ("cheatsheet.md", 1199, "within"), ("cheatsheet.md", 1200, "within"), ("cheatsheet.md", 1201, "over"),
    ],
)
def test_supporting_file_boundaries(tmp_path, no_tiktoken, name, count, expected):
    skill = make_skill(tmp_path / "s")
    (skill / name).write_text(BOUNDARY_TEXT[count], encoding="utf-8")
    report = dt.budget_report(skill)
    e = entry(report, name)
    assert e["tokens"]["estimate:extractor"] == count
    assert e["status"] == expected


@pytest.mark.parametrize("count,expected", [(3999, "within"), (4000, "over"), (4001, "over")])
def test_skill_body_boundaries(tmp_path, no_tiktoken, count, expected):
    skill = make_skill(tmp_path / "s")
    # The body is everything after the closing frontmatter fence; the frontmatter
    # is excluded from the body count.
    (skill / "SKILL.md").write_text(frontmatter() + BOUNDARY_TEXT[count], encoding="utf-8")
    report = dt.budget_report(skill)
    e = entry(report, "SKILL.md#body")
    assert e["tokens"]["estimate:extractor"] == count
    assert e["status"] == expected


# ---------------------------------------------------------- behaviour fixtures

def test_all_within_limits_and_totals_add_up(tmp_path, no_tiktoken):
    report = dt.budget_report(make_skill(tmp_path / "s"))
    assert report["summary"]["over"] == 0
    ext = "estimate:extractor"
    whole = entry(report, "SKILL.md")["tokens"][ext]
    on_demand = sum(f["tokens"][ext] for f in report["files"] if f["role"] == "on-demand")
    resident = sum(f["tokens"][ext] for f in report["files"] if f["role"] == "resident")
    assert report["totals"]["on_demand"][ext] == on_demand
    assert report["totals"]["resident"][ext] == resident
    assert report["totals"]["pack"][ext] == whole + on_demand


def test_single_oversized_file_is_the_only_over(tmp_path, no_tiktoken):
    skill = make_skill(tmp_path / "s")
    (skill / "cheatsheet.md").write_text(words(1050), encoding="utf-8")  # 1,400 tokens
    report = dt.budget_report(skill)
    over = [f["path"] for f in report["files"] if f["status"] == "over"]
    assert over == ["cheatsheet.md"]
    assert entry(report, "cheatsheet.md")["budget"]["source"] == "GENERATION.md:L134"


def test_long_chapter_is_above_target_never_over(tmp_path, no_tiktoken, capsys):
    skill = make_skill(tmp_path / "s")
    (skill / "chapters" / "ch01-topic-1.md").write_text(words(2625), encoding="utf-8")  # 3,500
    report = dt.budget_report(skill, book_type="technical", depth="study")
    e = entry(report, "chapters/ch01-topic-1.md")
    assert e["budget"]["kind"] == "target"
    assert e["budget"]["range"] == [2000, 3000]
    assert e["status"] == "above-target"
    assert report["summary"]["over"] == 0
    code, _out, _err = run_main(["--budget-report", "--skill-dir", str(skill)], capsys)
    assert code == 0


def test_chapter_range_without_book_type_or_depth_is_the_full_span(tmp_path, no_tiktoken):
    report = dt.budget_report(make_skill(tmp_path / "s"))
    e = entry(report, "chapters/ch01-topic-1.md")
    assert e["budget"]["range"] == [800, 3000]
    assert e["budget"]["cell"] == "unknown"


def test_code_heavy_chapter_flags_divergence(tmp_path, no_tiktoken):
    skill = make_skill(tmp_path / "s")
    code = "```python\n" + "\n".join(
        f'    result_{i} = compute_value(alpha_beta, gamma_delta, {{"k": [1, 2, 3]}})' for i in range(150)
    ) + "\n```\n"
    (skill / "chapters" / "ch02-topic-2.md").write_text("# Chapter 2\n\n" + code, encoding="utf-8")
    report = dt.budget_report(skill)
    flagged = [f["path"] for f in report["files"] if f["divergence"]]
    assert flagged == ["chapters/ch02-topic-2.md"]


def test_chinese_skill_text_uses_the_extractor_estimate(tmp_path, no_tiktoken):
    skill = make_skill(tmp_path / "s")
    text = "上下文预算是每个技能文件的令牌上限。" * 60
    (skill / "glossary.md").write_text(text, encoding="utf-8")
    e = entry(dt.budget_report(skill), "glossary.md")
    assert e["tokens"]["estimate:extractor"] == estimate_tokens(text)
    assert e["tokens"]["estimate:extractor"] > 100


def test_missing_optional_files_are_absent(tmp_path, no_tiktoken, capsys):
    skill = make_skill(tmp_path / "s", with_glossary=False, with_chapters=False)
    report = dt.budget_report(skill)
    assert entry(report, "glossary.md")["status"] == "absent"
    assert not any(f["path"].startswith("chapters/") for f in report["files"])
    code, _out, _err = run_main(["--budget-report", "--skill-dir", str(skill)], capsys)
    assert code == 0


def test_description_is_resident_and_excluded_from_body(tmp_path, no_tiktoken):
    skill = make_skill(tmp_path / "s")
    description = words(150)
    body = skill_body()
    (skill / "SKILL.md").write_text(frontmatter(description) + body, encoding="utf-8")
    report = dt.budget_report(skill)
    desc = entry(report, "SKILL.md#description")
    assert desc["role"] == "resident"
    assert desc["tokens"]["estimate:extractor"] == estimate_tokens(description)
    assert entry(report, "SKILL.md#body")["tokens"]["estimate:extractor"] == estimate_tokens(body)
    assert entry(report, "SKILL.md")["status"] == "info"


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_symlinked_markdown_is_skipped(tmp_path, no_tiktoken):
    outside = tmp_path / "outside.md"
    outside.write_text(words(5000), encoding="utf-8")
    skill = make_skill(tmp_path / "s")
    (skill / "chapters" / "ch99-link.md").symlink_to(outside)
    report = dt.budget_report(skill)
    assert "chapters/ch99-link.md" in report["skipped"]
    assert not any(f["path"] == "chapters/ch99-link.md" for f in report["files"])


def test_core_frameworks_section_is_reported_as_a_target(tmp_path, no_tiktoken):
    e = entry(dt.budget_report(make_skill(tmp_path / "s")), "SKILL.md#core-frameworks")
    assert e["budget"]["kind"] == "target"
    assert e["status"] == "noted"


# ------------------------------------------------- read-only, determinism, labels

def _hashes(root: Path) -> dict:
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*")) if p.is_file()
    }


def test_report_never_modifies_the_skill(tmp_path, no_tiktoken, capsys):
    skill = make_skill(tmp_path / "s")
    (skill / "patterns.md").write_text(words(3000), encoding="utf-8")  # over the limit
    before = _hashes(skill)
    run_main(["--budget-report", "--skill-dir", str(skill), "--json"], capsys)
    run_main(["--budget-report", "--skill-dir", str(skill)], capsys)
    assert _hashes(skill) == before


def test_json_output_is_deterministic(tmp_path, no_tiktoken, capsys):
    skill = make_skill(tmp_path / "s")
    _c1, out1, _e1 = run_main(["--budget-report", "--skill-dir", str(skill), "--json"], capsys)
    _c2, out2, _e2 = run_main(["--budget-report", "--skill-dir", str(skill), "--json"], capsys)
    assert out1 == out2
    json.loads(out1)


def test_tokenizer_never_changes_a_status(tmp_path, monkeypatch):
    skill = make_skill(tmp_path / "s")
    (skill / "cheatsheet.md").write_text(words(1050), encoding="utf-8")
    monkeypatch.setitem(sys.modules, "tiktoken", None)
    without = dt.budget_report(skill)
    assert without["token_methods"]["tokenizer:tiktoken/cl100k_base"] == "unavailable"
    assert all(f["tokens"]["tokenizer:tiktoken/cl100k_base"] == "unavailable" for f in without["files"])

    class FakeEncoding:
        def encode(self, text):
            return list(text)  # deliberately far from the estimate

    fake = types.ModuleType("tiktoken")
    fake.get_encoding = lambda name: FakeEncoding()
    monkeypatch.setitem(sys.modules, "tiktoken", fake)
    with_tok = dt.budget_report(skill)
    assert with_tok["token_methods"]["tokenizer:tiktoken/cl100k_base"] == "available"
    assert [(f["path"], f["status"]) for f in with_tok["files"]] == \
        [(f["path"], f["status"]) for f in without["files"]]


def test_every_token_count_carries_its_method_label(tmp_path, stub_tiktoken):
    report = dt.budget_report(make_skill(tmp_path / "s"))

    def walk(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "tokens":
                    assert set(value) == METHOD_LABELS, value
                else:
                    # Any other key naming tokens must itself be a method label.
                    assert "token" not in key or key in METHOD_LABELS | {"token_methods"}, key
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(report)
    for scope in report["totals"].values():
        assert set(scope) == METHOD_LABELS
    assert report["status_basis"] == "estimate:extractor"


def test_text_report_names_the_methods(tmp_path, no_tiktoken, capsys):
    code, out, _err = run_main(["--budget-report", "--skill-dir", str(make_skill(tmp_path / "s"))], capsys)
    assert code == 0
    assert "estimate:extractor" in out
    assert "tokenizer:tiktoken/cl100k_base: unavailable" in out
    assert "advisory" in out.lower()


# ------------------------------------------------------- errors and regressions

def test_missing_skill_md_is_an_input_error(tmp_path, no_tiktoken, capsys):
    (tmp_path / "empty").mkdir()
    code, _out, err = run_main(["--budget-report", "--skill-dir", str(tmp_path / "empty")], capsys)
    assert code == 1
    assert "SKILL.md" in err


def test_budget_report_requires_skill_dir(capsys):
    with pytest.raises(SystemExit) as exc:
        run_main(["--budget-report"], capsys)
    assert exc.value.code == 2


def test_neither_mode_keeps_the_full_text_error(capsys):
    with pytest.raises(SystemExit) as exc:
        run_main([], capsys)
    assert exc.value.code == 2
    assert "--full-text" in capsys.readouterr().err


GOLDEN_BOOK = "Contents\nChapter 1 Basics\nChapter 2 Retries\nChapter 3 Budgets\n\n" + "".join(
    f"Chapter {i} Title{i}\n" + " ".join(f"word{i}x{j % 37}" for j in range(300 * i)) + "\n\n"
    for i in (1, 2, 3)
)

# Discovery Loop Tax stdout captured at the branch base (after the CJK fix),
# tiktoken absent. The default mode must stay byte-identical.
GOLDEN_STDOUT = """Discovery Loop Tax — measured on a real book

  token method : extractor estimate: words/0.75, CJK chars/1.5 (tiktoken not installed)
  source       : book.txt
  chapters      : 3 detected
  target        : chapter 2  (Chapter 2 Title2)
  book total    : 2,425 tokens

  Cost to answer ONE targeted question (tokens entering context):

    context-dump      :     2,425   (resident, re-billed EVERY turn)
    discovery (best)  :       805   ToC (1) + raw target chapter (804)
    discovery (loop)  :     1,209   + 1 prior chapter for a missing definition (404)
    book-to-skill     :     1,100   core [design cap (no --skill-dir)] (100) + compiled chapter (1,000)

  book-to-skill advantage:
    vs context-dump   : 2.2x fewer tokens
    vs discovery best : 0.7x fewer tokens
    vs discovery loop : 1.1x fewer tokens

  Note: the discovery figures are a model using the book's real ToC/chapter
  sizes; a single read, not a recurring cost. context-dump recurs every turn.
"""


def test_discovery_loop_tax_output_is_unchanged(tmp_path, no_tiktoken, capsys):
    book = tmp_path / "book.txt"
    book.write_text(GOLDEN_BOOK, encoding="utf-8")
    code, out, _err = run_main(
        ["--full-text", str(book), "--target-chapter", "2", "--core-tokens", "100"], capsys)
    assert code == 0
    assert out == GOLDEN_STDOUT


def test_cli_leaves_no_bytecode_in_the_skill_dir(tmp_path):
    skill = make_skill(tmp_path / "s")
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": ""}
    env.pop("PYTHONDONTWRITEBYTECODE")
    proc = subprocess.run(
        [sys.executable, str(TOOLS_DIR / "discovery_tax.py"), "--budget-report", "--skill-dir", str(skill)],
        capture_output=True, text=True, env=env, check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "Context budget report" in proc.stdout
    assert not list(skill.rglob("__pycache__"))


# --------------------------------------------------------- GENERATION.md contract

def test_limits_table_matches_generation_md():
    lines = (REPO / "GENERATION.md").read_text(encoding="utf-8").splitlines()
    wording = {"<": "under", "<=": "Max"}
    for name, limit in dt.LIMITS.items():
        for line_no in limit["lines"]:
            text = lines[line_no - 1]
            assert f"{limit['value']:,}" in text, (name, line_no, text)
            assert wording[limit["op"]].lower() in text.lower(), (name, line_no, text)


def test_patterns_limit_is_the_same_for_generation_and_fold_in():
    text = (REPO / "GENERATION.md").read_text(encoding="utf-8")
    assert "2,500" not in text
    assert dt.LIMITS["patterns.md"]["lines"] == (117, 457)
