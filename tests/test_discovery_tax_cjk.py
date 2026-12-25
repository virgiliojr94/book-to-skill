"""
discovery_tax's no-tiktoken fallback must agree with the extractor's estimate.

Chinese and Japanese carry little or no whitespace, so a words/0.75 count
collapses a whole paragraph to one or two tokens. The extractor's
``estimate_tokens()`` already counts CJK codepoints; discovery_tax reuses it so
the two tools report the same number for the same text. For text without CJK
characters the numbers must stay exactly as before: only the method label in
``token_method()`` may change.
"""

import importlib.util
import sys
import types
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO / "tools"
sys.path.insert(0, str(REPO))
spec = importlib.util.spec_from_file_location("discovery_tax_cjk", TOOLS_DIR / "discovery_tax.py")
dt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dt)

from book_to_skill.config import CJK_CHARS_PER_TOKEN  # noqa: E402
from book_to_skill.utils import estimate_tokens  # noqa: E402

LATIN_FIXTURES = [
    REPO / "evals" / "fixtures" / "pd00-synthetic-book.txt",
    REPO / "evals" / "fixtures" / "pd03-book.txt",
    REPO / "docs" / "articles" / "fixtures" / "fidelity-gate" / "full_text.txt",
    REPO / "distribution" / "demo" / "expected-extraction-full_text.txt",
]

# Synthetic text only; no book content.
CHINESE = "上下文预算是每个技能文件的令牌上限。" * 200
JAPANESE = "これは上下文の予算を確かめるための合成テキストです。" * 120


def _legacy_count(text: str) -> int:
    """The fallback as it was before this fix: words / 0.75, no CJK handling."""
    return int(len(text.split()) / 0.75)


@pytest.fixture
def no_tiktoken(monkeypatch):
    # A None entry in sys.modules makes `import tiktoken` raise ImportError.
    monkeypatch.setitem(sys.modules, "tiktoken", None)


def _run_main(argv, capsys):
    old = sys.argv
    sys.argv = argv
    try:
        code = dt.main()
    finally:
        sys.argv = old
    return code, capsys.readouterr().out


@pytest.mark.parametrize("text", [CHINESE, JAPANESE], ids=["chinese", "japanese"])
def test_cjk_fallback_matches_extractor_estimate(no_tiktoken, text):
    assert dt.count_tokens(text) == estimate_tokens(text)


@pytest.mark.parametrize("text", [CHINESE, JAPANESE], ids=["chinese", "japanese"])
def test_cjk_fallback_is_not_collapsed(no_tiktoken, text):
    cjk_chars = sum(1 for ch in text if not ch.isspace())
    # Before the fix this was 1 for the whole string.
    assert dt.count_tokens(text) >= int(cjk_chars / CJK_CHARS_PER_TOKEN) * 0.9


def test_token_method_names_extractor_estimate(no_tiktoken):
    label = dt.token_method()
    assert "tiktoken not installed" in label
    assert "CJK" in label


@pytest.mark.parametrize("path", LATIN_FIXTURES, ids=lambda p: p.name)
def test_latin_numbers_unchanged(no_tiktoken, path):
    text = path.read_text(encoding="utf-8")
    assert dt.count_tokens(text) == _legacy_count(text)
    for _num, _heading, body in dt.split_chapters(text):
        assert dt.count_tokens(body) == _legacy_count(body)


@pytest.mark.parametrize("path", LATIN_FIXTURES, ids=lambda p: p.name)
def test_latin_report_unchanged_except_method_line(no_tiktoken, path, capsys, monkeypatch):
    argv = ["discovery_tax.py", "--full-text", str(path), "--target-chapter", "2", "--core-tokens", "40"]
    code_new, out_new = _run_main(argv, capsys)
    monkeypatch.setattr(dt, "count_tokens", _legacy_count)
    code_old, out_old = _run_main(argv, capsys)

    assert code_new == code_old

    def strip_method(out):
        return [ln for ln in out.splitlines() if not ln.lstrip().startswith("token method")]

    assert strip_method(out_new) == strip_method(out_old)


def test_tiktoken_path_unchanged(monkeypatch):
    class FakeEncoding:
        def encode(self, text):
            return list(text)

    fake = types.ModuleType("tiktoken")
    fake.get_encoding = lambda name: FakeEncoding()
    monkeypatch.setitem(sys.modules, "tiktoken", fake)

    assert dt.count_tokens(CHINESE) == len(CHINESE)
    assert dt.token_method() == "tiktoken cl100k_base (real BPE)"
