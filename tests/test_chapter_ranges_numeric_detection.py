"""`chapter_ranges` must be built for numeric and structural detection too.

Only the PDF-outline path published `chapter_titles`, and the consolidation step
built top-level `chapter_ranges` solely for `chapters_method == "outline"`. So a
book whose chapters were found by the numeric or structural scan got
`chapters_detected: 8` and no ranges at all, and Step 7 of `SKILL.md` ("use
top-level `chapter_ranges` ... otherwise grep for chapter headings") always took
the grep fallback. That fallback lands on the ToC rows, which are the first
matches in the text, not the body headings. (Issue #348)

The titles have to be the *body* headings. A book whose ToC and body both carry
"Chapter 1. Alpha" produces two entries during detection, and the ToC row keeps
its leader and page number -- a string `chapter_line_ranges` can never match,
because `_is_disqualified_chapter_line` rejects leader rows. Keeping the last
occurrence per chapter number yields the clean body title.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from book_to_skill.utils import chapter_line_ranges, detect_structure, main

# A ToC whose rows carry dot leaders and page numbers, then the body headings.
TOC_AND_BODY = (
    "Contents\n\n"
    "Chapter 1. Alpha ........ 9\n"
    "Chapter 2. Beta ......... 25\n\n"
    "Chapter 1. Alpha\n\n"
    "Opening of the first chapter.\nStill the first chapter.\n\n"
    "Chapter 2. Beta\n\n"
    "Opening of the second chapter.\n"
)
BARE_TOC = "Contents\n\nChapter 1. Alpha\n9\nChapter 2. Beta\n25\n\n"
BODY = "Chapter 1. Alpha\n\nbody a\n\nChapter 2. Beta\n\nbody b\n"
STRUCTURAL = (
    "# Book Title\n\n"
    "## Alpha\n\nFirst section body.\n\n"
    "## Beta\n\nSecond section body.\n"
)


def _run(tmp_path, monkeypatch, text, suffix=".md"):
    tmp_path.mkdir(parents=True, exist_ok=True)
    source = tmp_path / f"book{suffix}"
    source.write_text(text, encoding="utf-8")
    out_dir = tmp_path / "out"
    out_meta = out_dir / "metadata.json"
    monkeypatch.setenv("BOOK_SKILL_WORKDIR", str(out_dir))
    monkeypatch.setattr("book_to_skill.utils.OUTPUT_DIR", out_dir)
    monkeypatch.setattr("book_to_skill.utils.OUTPUT_TEXT", out_dir / "full_text.txt")
    monkeypatch.setattr("book_to_skill.utils.OUTPUT_META", out_meta)
    monkeypatch.setattr("book_to_skill.utils.prepare_dependencies", lambda *a: None)
    monkeypatch.setattr("sys.argv", ["extract.py", str(source), "--install-missing", "no"])

    main()
    return (
        json.loads(out_meta.read_text(encoding="utf-8")),
        (out_dir / "full_text.txt").read_text(encoding="utf-8"),
    )


class TestNumericChapterTitles:
    def test_three_digit_chapters_keep_separate_ranges_and_exclude_years(self):
        titles = [f"Chapter {n}. Example" for n in range(1, 121)]
        text = "".join(f"{title}\nBody text.\n\n" for title in titles)
        text += "Chapter 2025. Example\n"

        structure = detect_structure(text)
        assert structure["chapters_detected"] == 120
        assert structure["chapter_titles"] == titles
        ranges = chapter_line_ranges(text, structure["chapter_titles"])
        assert len(ranges) == 120
        assert ranges[98]["end_line"] == 297
        assert ranges[99]["start_line"] == 298

    def test_chinese_volumes_do_not_replace_earlier_chapters(self):
        text = "第一卷\n第一章\n甲\n第二章\n乙\n第三章\n丙\n第二卷\n第四章\n丁\n"
        structure = detect_structure(text)

        assert structure["chapter_titles"] == ["第一章", "第二章", "第三章", "第四章"]
        ranges = chapter_line_ranges(text, structure["chapter_titles"])
        assert [r["start_line"] for r in ranges] == [2, 4, 6, 9]

    def test_chinese_volume_only_book_keeps_numeric_fallback(self):
        structure = detect_structure("第一卷 起点\n甲\n第二卷 终点\n乙\n")
        assert structure["chapter_titles"] == ["第一卷 起点", "第二卷 终点"]
        assert structure["chapters_method"] == "numeric"

    def test_marked_chinese_volumes_do_not_inflate_chapter_count(self):
        text = "# 第一卷\n## 第三章\n甲\n# 二卷\n## 第四章\n乙\n"
        assert detect_structure(text)["chapter_titles"] == ["## 第三章", "## 第四章"]

    def test_prose_about_a_round_does_not_replace_a_chapter(self):
        text = "第一章\n第二章\n第三章\n第四章\n第三回合即将开始。"
        assert detect_structure(text)["chapter_titles"] == ["第一章", "第二章", "第三章", "第四章"]
        assert detect_structure("第一回 开场\n第二回 合作")["chapter_titles"] == [
            "第一回 开场", "第二回 合作",
        ]

    def test_numeric_detection_publishes_body_titles(self):
        """The ToC rows are detected as headings but must not become titles."""
        structure = detect_structure(TOC_AND_BODY)

        assert structure["chapters_method"] == "numeric"
        assert structure["chapter_titles"] == ["Chapter 1. Alpha", "Chapter 2. Beta"]

    def test_toc_rows_are_still_in_the_sample(self):
        """Guards the premise: detection does see both copies of each heading."""
        sample = detect_structure(TOC_AND_BODY)["chapter_headings_sample"]

        assert "Chapter 1. Alpha ........ 9" in sample
        assert sample.count("Chapter 1. Alpha") == 1

    def test_structural_detection_publishes_titles(self):
        structure = detect_structure(STRUCTURAL)

        assert structure["chapters_method"] == "structural"
        assert structure["chapter_titles"] == ["## Alpha", "## Beta"]

    def test_no_titles_key_without_chapters(self):
        """Back-compat: the key is absent, not empty, when nothing is detected."""
        structure = detect_structure("Just prose, no headings at all.\n")

        assert structure["chapters_method"] == "none"
        assert "chapter_titles" not in structure

    def test_markdown_prefixed_numeric_headings_round_trip(self):
        """A converted ebook's "## Chapter 1: Alpha" must still resolve."""
        text = "## Chapter 1: Alpha\n\nbody a\n\n## Chapter 2: Beta\n\nbody b\n"
        titles = detect_structure(text)["chapter_titles"]

        ranges = chapter_line_ranges(text, titles)
        assert [r["start_line"] for r in ranges] == [1, 5]


class TestRangesAnchorOnTheBody:
    def test_ranges_skip_the_toc_rows(self):
        titles = detect_structure(TOC_AND_BODY)["chapter_titles"]
        lines = TOC_AND_BODY.splitlines()

        ranges = chapter_line_ranges(TOC_AND_BODY, titles)
        assert [lines[r["start_line"] - 1] for r in ranges] == [
            "Chapter 1. Alpha",
            "Chapter 2. Beta",
        ]
        # Ranges are inclusive and contiguous: chapter 1 ends on the line
        # before chapter 2 starts, so the body is covered without overlap.
        assert ranges[0]["end_line"] == ranges[1]["start_line"] - 1

    def test_bare_toc_before_body(self):
        text = BARE_TOC + BODY
        ranges = chapter_line_ranges(text, detect_structure(text)["chapter_titles"])
        assert [r["start_line"] for r in ranges] == [8, 12]
        assert ranges[0]["end_line"] == 11

    def test_bare_toc_after_body(self):
        text = BODY + BARE_TOC
        ranges = chapter_line_ranges(text, detect_structure(text)["chapter_titles"])
        assert [r["start_line"] for r in ranges] == [1, 5]

    def test_bare_toc_at_both_ends(self):
        text = BARE_TOC + BODY + BARE_TOC
        ranges = chapter_line_ranges(text, detect_structure(text)["chapter_titles"])
        assert [r["start_line"] for r in ranges] == [8, 12]

    def test_equal_and_incomplete_repeats_keep_first_body(self):
        text = BODY + BODY + "Chapter 1. Alpha\n"
        ranges = chapter_line_ranges(text, detect_structure(text)["chapter_titles"])
        assert [r["start_line"] for r in ranges] == [1, 5]


class TestMetadataGetsRanges:
    def test_numeric_metadata_has_top_level_ranges(self, tmp_path, monkeypatch):
        """The exact gap in the report: numeric detection, no chapter_ranges."""
        meta, full_text = _run(tmp_path, monkeypatch, TOC_AND_BODY)

        assert meta["chapters_method"] == "numeric"
        ranges = meta["chapter_ranges"]
        assert [r["title"] for r in ranges] == ["Chapter 1. Alpha", "Chapter 2. Beta"]
        # Ranges are 1-based inclusive line numbers into full_text.txt, which
        # carries a SOURCE banner the detection text does not.
        lines = full_text.splitlines()
        assert lines[ranges[0]["start_line"] - 1] == "Chapter 1. Alpha"
        assert lines[ranges[1]["start_line"] - 1] == "Chapter 2. Beta"

    def test_structural_metadata_has_top_level_ranges(self, tmp_path, monkeypatch):
        meta, full_text = _run(tmp_path, monkeypatch, STRUCTURAL)

        assert meta["chapters_method"] == "structural"
        lines = full_text.splitlines()
        starts = [r["start_line"] for r in meta["chapter_ranges"]]
        assert [lines[s - 1] for s in starts] == ["## Alpha", "## Beta"]

    def test_per_source_record_also_has_ranges(self, tmp_path, monkeypatch):
        meta, _ = _run(tmp_path, monkeypatch, TOC_AND_BODY)

        source = meta["sources"][0]
        assert [r["title"] for r in source["chapter_ranges"]] == [
            "Chapter 1. Alpha",
            "Chapter 2. Beta",
        ]
