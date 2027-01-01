"""Sample headings stay inside longer Markdown fences until a valid closer."""

import json
import sys
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from book_to_skill.utils import (
    _closed_fence_line_numbers,
    chapter_line_ranges,
    detect_structure,
    main,
)


@pytest.mark.parametrize("marker", ["`", "~"])
def test_shorter_marker_does_not_close_outer_fence(marker):
    lines = [
        "before",
        marker * 4 + "markdown",
        marker * 3,
        "## Sample title",
        marker * 3,
        marker * 4,
        "after",
    ]

    assert _closed_fence_line_numbers(lines) == set(range(1, 6))


@pytest.mark.parametrize("marker", ["`", "~"])
def test_marker_with_info_string_cannot_close_fence(marker):
    lines = [marker * 3, marker * 4 + "python", "## Sample title", marker * 3]

    assert _closed_fence_line_numbers(lines) == {0, 1, 2, 3}


@pytest.mark.parametrize("marker", ["`", "~"])
def test_shorter_marker_without_valid_closer_keeps_unclosed_policy(marker):
    # The extractor deliberately leaves truly unclosed blocks reachable.
    assert _closed_fence_line_numbers([marker * 4, "text", marker * 3]) == set()


@pytest.mark.parametrize("marker", ["`", "~"])
def test_longer_closer_with_whitespace_is_valid(marker):
    lines = ["  " + marker * 3 + "python", "code", " " + marker * 5 + " \t"]

    assert _closed_fence_line_numbers(lines) == {0, 1, 2}


def _handbook(sample):
    return (
        "# Handbook\n\n## Alpha\nFirst real section.\n\n"
        "````markdown\n```python\n"
        f"{sample}\n"
        "```\n````\n\n## Beta\nSecond real section.\n"
    )


def test_structural_scan_ignores_headings_inside_nested_fence_example():
    structure = detect_structure(_handbook("## Sample title"))

    assert structure["chapters_detected"] == 2
    assert structure["chapters_method"] == "structural"
    assert structure["chapter_headings_sample"] == ["## Alpha", "## Beta"]


def test_numeric_scan_ignores_chapter_examples_inside_nested_fence():
    structure = detect_structure(_handbook("Chapter 7 Example\nChapter 8 Example"))

    assert structure["chapters_detected"] == 2
    assert structure["chapters_method"] == "structural"
    assert structure["chapter_headings_sample"] == ["## Alpha", "## Beta"]


def test_wider_sequence_in_a_closed_fence_cannot_replace_real_headings():
    text = (
        "## Alpha\nfirst\n## Beta\nsecond\n\n"
        "~~~md\n## Alpha\nsample 1\nsample 2\n## Beta\n~~~\n"
    )
    titles = detect_structure(text)["chapter_titles"]
    assert titles == ["## Alpha", "## Beta"]
    assert [r["start_line"] for r in chapter_line_ranges(text, titles)] == [1, 3]


def test_range_start_ignores_a_copy_of_the_real_title_inside_a_nested_fence():
    text = _handbook("## Beta")
    titles = detect_structure(text)["chapter_titles"]

    assert chapter_line_ranges(text, titles) == [
        {"title": "## Alpha", "start_line": 3, "end_line": 11},
        {"title": "## Beta", "start_line": 12, "end_line": 13},
    ]


@pytest.mark.parametrize("example", ["Part I", "Appendix A", "Index"])
def test_range_end_ignores_framing_headings_inside_fences(example):
    text = f"## Alpha\n~~~\n\n{example}\n\n~~~\nstill A\n## Beta\nbody"

    ranges = chapter_line_ranges(text, ["## Alpha", "## Beta"], range_end_titles=["Index"])
    assert ranges[0]["end_line"] == 7


def test_closing_fence_is_not_a_blank_line_before_an_appendix():
    text = "## Alpha\n~~~\ntext\n~~~\nAppendix A\n\nstill A\n## Beta\nbody"
    assert chapter_line_ranges(text, ["## Alpha", "## Beta"])[0]["end_line"] == 7


@pytest.mark.parametrize("case", [("~~~\nBeta\n~~~", 9), ("~~~\n~~~\nBeta", 7)])
def test_chapter_marker_does_not_look_into_or_across_a_block(case):
    example, start = case
    text = f"CHAPTER 1\nAlpha\nbody\nCHAPTER 2\n{example}\nstill A\nCHAPTER 2\nBeta\nbody"
    ranges = chapter_line_ranges(text, ["Chapter 1. Alpha", "Chapter 2. Beta"])
    assert ranges[1]["start_line"] == start


def test_page_breaks_keep_the_ground_check_line_numbers():
    text = "## Alpha\n~~~\n## Beta\n\f~~~\nend\n\f## Beta\nbody"
    assert chapter_line_ranges(text, ["## Alpha", "## Beta"])[1]["start_line"] == 6


def test_unclosed_fence_still_allows_later_chapters():
    text = "## Alpha\n~~~\nsample\n## Beta\nbody"
    assert chapter_line_ranges(text, ["## Alpha", "## Beta"])[1]["start_line"] == 4


@pytest.mark.parametrize("name", ["handbook.md", "guide\u2028````sample.md"])
def test_cli_records_real_chapters_without_removing_code_sample(tmp_path, monkeypatch, name):
    source = tmp_path / name
    text = _handbook("## Sample title")
    source.write_text(text, encoding="utf-8")
    output_dir = tmp_path / "output"

    monkeypatch.setattr("book_to_skill.utils.prepare_dependencies", lambda *args: None)
    monkeypatch.setattr("book_to_skill.utils.OUTPUT_DIR", output_dir)
    monkeypatch.setattr("book_to_skill.utils.OUTPUT_TEXT", output_dir / "full_text.txt")
    monkeypatch.setattr("book_to_skill.utils.OUTPUT_META", output_dir / "metadata.json")
    monkeypatch.setattr(
        sys, "argv", ["extract.py", str(source), "--install-missing", "no"]
    )

    main()

    corpus = (output_dir / "full_text.txt").read_text(encoding="utf-8")
    metadata = json.loads((output_dir / "metadata.json").read_text(encoding="utf-8"))
    assert corpus.endswith(text.rstrip())
    for record in [metadata, metadata["sources"][0]]:
        assert record["chapters_detected"] == 2
        assert record["chapters_method"] == "structural"
        assert record["chapter_headings_sample"] == ["## Alpha", "## Beta"]
        assert [r["title"] for r in record["chapter_ranges"]] == record["chapter_headings_sample"]


@pytest.mark.parametrize("ending", ["", "\n", "\r\n", "\n\f"])
def test_cli_does_not_pair_fences_across_files(tmp_path, monkeypatch, ending):
    first = tmp_path / "first.md"
    second = tmp_path / "second.md"
    first.write_bytes(("## Alpha\n~~~\n## Beta\nfirst body" + ending).encode())
    second.write_bytes(b"~~~\n## Example\n## Beta\n## Gamma\n~~~\n## Gamma\nsecond body")
    output_dir = tmp_path / "output"
    metadata_path = output_dir / "metadata.json"
    monkeypatch.setattr("book_to_skill.utils.prepare_dependencies", lambda *args: None)
    monkeypatch.setattr("book_to_skill.utils.OUTPUT_DIR", output_dir)
    monkeypatch.setattr("book_to_skill.utils.OUTPUT_TEXT", output_dir / "full_text.txt")
    monkeypatch.setattr("book_to_skill.utils.OUTPUT_META", metadata_path)
    monkeypatch.setattr(
        sys, "argv", ["extract.py", str(first), str(second), "--install-missing", "no"]
    )

    main()

    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    assert metadata["chapter_titles"] == ["## Alpha", "## Beta", "## Gamma"]
    assert metadata["chapter_ranges"][1]["start_line"] == 7
    assert metadata["chapter_ranges"][2]["start_line"] == metadata["chapter_ranges"][2]["end_line"] - 1
