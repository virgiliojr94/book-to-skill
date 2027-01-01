"""Running headers carrying page numbers must not become chapters (#404).

Two layers of protection:
1. Root cause in ``clean_pdftotext``: page-edge running headers/footers that
   pair a changing page number with the same repeated title (for example
   ``"2      Book Title"`` on even pages or ``"Book Title      3"`` on odd
   pages) are stripped even when they appear on half or fewer of the pages.
2. Second line of defence in ``detect_structure`` / ``main``: if three or more
   distinct bare numbers still share the same normalized title
   (e.g. from non-edge headers or plain-text inputs), flag the chapter map as
   unreliable, emit a warning, and suppress ``chapter_ranges`` for the affected
   source and consolidated metadata while retaining ranges on clean sources.
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import sys
import time
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from book_to_skill.parsers.pdf import _page_numbered_edge_key, clean_pdftotext
from book_to_skill.utils import detect_structure, main

needs_pdf_extractor = pytest.mark.skipif(
    shutil.which("pdftotext") is None
    and importlib.util.find_spec("pypdf") is None
    and importlib.util.find_spec("pdfminer") is None,
    reason="needs pdftotext, pypdf, or pdfminer.six",
)


def _write_pdf(path: Path, pages: list[list[str]]) -> None:
    """Write a minimal pure-Python PDF 1.4 with one page per entry."""

    def esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    objs: list[str | None] = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        None,
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    kids: list[int] = []
    for lines in pages:
        body = (
            "BT /F1 12 Tf 72 720 Td 18 TL "
            + " ".join(f"({esc(ln)}) Tj T*" for ln in lines)
            + " ET"
        )
        objs.append(f"<< /Length {len(body)} >>\nstream\n{body}\nendstream")
        content = len(objs)
        objs.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {content} 0 R "
            "/Resources << /Font << /F1 3 0 R >> >> >>"
        )
        kids.append(len(objs))
    objs[1] = (
        f"<< /Type /Pages /Count {len(kids)} /Kids "
        f"[{' '.join(f'{k} 0 R' for k in kids)}] >>"
    )

    out = "%PDF-1.4\n"
    offsets: list[int] = []
    for number, obj in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{obj}\nendobj\n"
    xref_pos = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n"
    out += (
        f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref_pos}\n%%EOF\n"
    )
    path.write_bytes(out.encode("latin-1"))


def _run_extract(tmp_path: Path, monkeypatch, inputs: list[Path], capsys):
    out_dir = tmp_path / "out"
    out_meta = out_dir / "metadata.json"
    monkeypatch.setenv("BOOK_SKILL_WORKDIR", str(out_dir))
    monkeypatch.setattr("book_to_skill.utils.OUTPUT_DIR", out_dir)
    monkeypatch.setattr("book_to_skill.utils.OUTPUT_TEXT", out_dir / "full_text.txt")
    monkeypatch.setattr("book_to_skill.utils.OUTPUT_META", out_meta)
    monkeypatch.setattr("book_to_skill.utils.prepare_dependencies", lambda *a: None)
    monkeypatch.setattr(
        "sys.argv",
        [
            "extract.py",
            *[str(p) for p in inputs],
            "--mode",
            "text",
            "--install-missing",
            "no",
        ],
    )
    main()
    captured = capsys.readouterr()
    meta = json.loads(out_meta.read_text(encoding="utf-8"))
    return meta, captured.out


class TestCleanPdftotextPageNumberedRunningHeaders:
    def test_long_page_number_gap_is_fast(self):
        gap = " " * 20_000
        line = f"Field Notes{gap}42"

        start = time.perf_counter()
        assert _page_numbered_edge_key(line) == ("field notes", 42)
        # A near miss used to retry the separator at every space in the gap.
        assert _page_numbered_edge_key(line + ".") is None
        assert _page_numbered_edge_key(f"42{gap}Field Notes") == ("field notes", 42)
        assert time.perf_counter() - start < 0.5

    def test_short_second_chapter_preserves_first_opening(self):
        titles = ["Foundations", "Storage", "Replication", "Consensus"]
        openings = [f"{n}  {title}" for n, title in enumerate(titles, start=1)]
        pages = []
        for title, opening, length in zip(titles, openings, [10, 3, 10, 10]):
            for position in range(length):
                page = len(pages) + 1
                head = opening if position == 0 else f"{title}      {page}"
                pages.append(f"{head}\nBody prose on page {page}.")

        cleaned = clean_pdftotext("\f".join(pages))

        assert cleaned.startswith(openings[0] + "\n")
        assert cleaned.count(titles[0]) == 1
        assert detect_structure(cleaned)["chapter_titles"] == openings

    def test_one_problem_set_per_page_survives(self):
        headings = [f"Problem Set {n}" for n in range(1, 7)]
        pages = [
            f"{heading}\nBody {page}.\nWorkbook | {page}"
            for page, heading in enumerate(headings, start=1)
        ]

        cleaned = clean_pdftotext("\f".join(pages))

        assert [page.splitlines()[0] for page in cleaned.split("\f")] == headings
        assert "Workbook" not in cleaned

    @pytest.mark.parametrize("alternate_book_title", [False, True])
    def test_chapter_openings_survive_running_heads_with_the_same_title(
        self, alternate_book_title
    ):
        titles = [
            "Foundations of Systems",
            "Storage and Retrieval",
            "Replication Strategies",
            "Consensus and Fault Tolerance",
        ]
        openings = [f"{n}  {title}" for n, title in enumerate(titles, start=1)]
        pages = []
        for page in range(1, 41):
            chapter, position = divmod(page - 1, 10)
            lines = []
            if position == 0:
                lines.append(openings[chapter])
            elif page % 2 == 0:
                lines.append(f"{page}      {titles[chapter]}")
            elif alternate_book_title:
                lines.append(f"{page}      Applied Handbook")
            lines.append(f"Body prose on page {page}.")
            pages.append("\n".join(lines))

        cleaned = clean_pdftotext("\f".join(pages))
        structure = detect_structure(cleaned)

        # Chapter 1 on page 1 even has the same number as the running head.
        assert cleaned.startswith(openings[0] + "\n")
        assert structure["chapters_detected"] == 4
        assert structure["chapter_titles"] == openings
        assert all(cleaned.count(title) == 1 for title in titles)
        assert "Applied Handbook" not in cleaned

    @pytest.mark.parametrize("label", ["Problem Set", "Case Study", "Study Session"])
    @needs_pdf_extractor
    def test_numbered_headings_every_third_page_survive_extraction(
        self, label, tmp_path, monkeypatch, capsys
    ):
        pdf_path = tmp_path / "exercises.pdf"
        pages = [[f"Body prose on page {page}."] for page in range(1, 13)]
        headings = [f"{label} {n}" for n in range(1, 5)]
        for index, heading in enumerate(headings):
            pages[3 * index].insert(0, heading)
        _write_pdf(pdf_path, pages)

        _run_extract(tmp_path, monkeypatch, [pdf_path], capsys)

        text = (tmp_path / "out" / "full_text.txt").read_text(encoding="utf-8")
        found = [line for line in text.splitlines() if line.startswith(label)]
        assert found == headings

    def test_only_numbers_tracking_the_same_page_offset_are_stripped(self):
        pages = [
            "Introductory text.\nField Notes      21",
            "",
            "More text.\nField Notes      23",
            "A separate item.\nField Notes      7",
            "Final text.\nField Notes      25",
        ]
        cleaned = clean_pdftotext("\f".join(pages))

        assert cleaned.count("Field Notes") == 1
        assert "Field Notes      7" in cleaned

    def test_running_head_starting_on_page_one_is_still_stripped(self):
        pages = [f"{page}      Applied Handbook\nBody {page}." for page in range(1, 5)]

        assert "Applied Handbook" not in clean_pdftotext("\f".join(pages))

    def test_roman_front_matter_headers_also_have_to_track_the_page(self):
        pages = [
            f"{number}      Editors' Notes\nBody {page}."
            for page, number in enumerate(["iv", "v", "x", "vii"], start=1)
        ]
        cleaned = clean_pdftotext("\f".join(pages))

        assert cleaned.count("Editors' Notes") == 1
        assert "x      Editors' Notes" in cleaned

    def test_even_page_running_headers_stripped_and_four_real_chapters_preserved(self):
        """40 pages, 4 real numbered chapters, running head with page number on even pages."""
        chapter_starts = {
            1: "1  Foundations of Systems",
            11: "2  Storage and Retrieval",
            21: "3  Replication Strategies",
            31: "4  Consensus and Fault Tolerance",
        }
        pages = []
        for page_num in range(1, 41):
            lines = []
            if page_num % 2 == 0:
                lines.append(f"{page_num}      Designing Reliable Systems")
            if page_num in chapter_starts:
                lines.append(chapter_starts[page_num])
            lines.append(
                f"Body prose on page {page_num} discussing architecture details."
            )
            pages.append("\n".join(lines))

        cleaned = clean_pdftotext("\f".join(pages))
        structure = detect_structure(cleaned)

        assert "Designing Reliable Systems" not in cleaned
        assert structure["chapters_method"] == "numeric"
        assert structure["chapters_detected"] == 4
        assert structure["chapter_titles"] == list(chapter_starts.values())
        assert not structure.get("chapter_map_unreliable")

    def test_trailing_and_alternating_verso_recto_headers_stripped(self):
        pages = [
            "1  First Chapter\nOpening text.",
            "2      System Architecture\nEven page body.",
            "System Architecture      3\nOdd page body.",
            "4      System Architecture\nSecond even page body.",
            "System Architecture      5\nSecond odd page body.",
            "2  Second Chapter\nFinal text.",
        ]
        cleaned = clean_pdftotext("\f".join(pages))
        structure = detect_structure(cleaned)

        assert "System Architecture" not in cleaned
        assert structure["chapters_detected"] == 2
        assert structure["chapter_titles"] == ["1  First Chapter", "2  Second Chapter"]

    def test_real_chapter_headings_with_numbers_are_not_stripped(self):
        """Bare 'Chapter N' and distinct numbered headings must survive cleanup."""
        pages = [
            "Chapter 1\nBody of chapter one.",
            "Chapter 2\nBody of chapter two.",
            "Chapter 3\nBody of chapter three.",
            "Chapter 4\nBody of chapter four.",
        ]
        cleaned = clean_pdftotext("\f".join(pages))
        structure = detect_structure(cleaned)

        assert structure["chapters_detected"] == 4
        assert structure["chapter_titles"] == [
            "Chapter 1",
            "Chapter 2",
            "Chapter 3",
            "Chapter 4",
        ]


class TestRepeatedRunningHeaderSecondLineOfDefence:
    @pytest.mark.parametrize(
        "titles",
        [
            [
                f"Lesson {n}: Review" if n % 5 == 0 else f"Lesson {n}: Topic {n}"
                for n in range(1, 16)
            ],
            [f"Chapter {n}. Example" for n in range(1, 121)],
        ],
        ids=["periodic-review", "repeated-example"],
    )
    def test_explicit_headings_with_repeated_titles_keep_ranges(
        self, titles, tmp_path, monkeypatch, capsys
    ):
        source = tmp_path / "book.txt"
        source.write_text(
            "".join(f"{title}\nBody text.\n\n" for title in titles), encoding="utf-8"
        )

        meta, _ = _run_extract(tmp_path, monkeypatch, [source], capsys)

        for record in (meta, meta["sources"][0]):
            assert not record.get("chapter_map_unreliable")
            assert "chapter_detection_warning" not in record
            assert [r["title"] for r in record["chapter_ranges"]] == titles

    def test_detect_structure_flags_three_distinct_numbers_with_same_title(self):
        """When numbered running headers survive extraction, flag the chapter map."""
        text = (
            "Preface prose.\n\n"
            "12      Running Book Header\n\nBody paragraph one.\n\n"
            "14      Running Book Header\n\nBody paragraph two.\n\n"
            "16      Running Book Header\n\nBody paragraph three.\n"
        )
        structure = detect_structure(text)

        assert structure["chapters_method"] == "numeric"
        assert structure["chapter_map_unreliable"] is True
        assert "running" in structure["chapter_detection_warning"].lower()

    def test_bare_chapter_numbers_without_repeated_title_are_not_flagged(self):
        text = (
            "Chapter 1\n\nBody one.\n\n"
            "Chapter 2\n\nBody two.\n\n"
            "Chapter 3\n\nBody three.\n"
        )
        structure = detect_structure(text)

        assert structure["chapters_detected"] == 3
        assert not structure.get("chapter_map_unreliable")
        assert "chapter_detection_warning" not in structure

    def test_unreliable_source_suppresses_ranges_and_warns_while_clean_source_keeps_ranges(
        self, tmp_path, monkeypatch, capsys
    ):
        """Mixed-source run: suppress ranges for affected source & top-level, keep clean source."""
        noisy = tmp_path / "noisy.txt"
        noisy.write_text(
            "Intro paragraph.\n\n"
            "10      Quarterly Field Notes\n\nPage ten text.\n\n"
            "12      Quarterly Field Notes\n\nPage twelve text.\n\n"
            "14      Quarterly Field Notes\n\nPage fourteen text.\n",
            encoding="utf-8",
        )
        clean = tmp_path / "clean.txt"
        clean.write_text(
            "Chapter 1. Alpha\n\nAlpha body.\n\n"
            "Chapter 2. Beta\n\nBeta body.\n\n"
            "Chapter 3. Gamma\n\nGamma body.\n",
            encoding="utf-8",
        )

        meta, stdout = _run_extract(tmp_path, monkeypatch, [noisy, clean], capsys)

        sources_by_name = {src["filename"]: src for src in meta["sources"]}
        noisy_src = sources_by_name["noisy.txt"]
        clean_src = sources_by_name["clean.txt"]

        assert noisy_src["chapter_map_unreliable"] is True
        assert "chapter_detection_warning" in noisy_src
        assert "chapter_ranges" not in noisy_src

        assert not clean_src.get("chapter_map_unreliable")
        assert [r["title"] for r in clean_src["chapter_ranges"]] == [
            "Chapter 1. Alpha",
            "Chapter 2. Beta",
            "Chapter 3. Gamma",
        ]

        assert meta["chapter_map_unreliable"] is True
        assert "chapter_detection_warning" in meta
        assert "chapter_ranges" not in meta
        assert "WARN" in stdout

    @needs_pdf_extractor
    def test_synthetic_pdf_with_running_headers_and_real_chapters_end_to_end(
        self, tmp_path, monkeypatch, capsys
    ):
        """End-to-end synthetic PDF: even-page running headers stripped, 3 real chapters kept."""
        pdf_path = tmp_path / "synthetic_book.pdf"
        pages = [
            ["Chapter 1. Signals", "Opening discussion of signal processing."],
            ["2      Applied Handbook", "Continuation of chapter one."],
            ["Chapter 2. Filters", "Filter design fundamentals."],
            ["4      Applied Handbook", "Continuation of chapter two."],
            ["Chapter 3. Estimation", "Estimation theory basics."],
            ["6      Applied Handbook", "Continuation of chapter three."],
        ]
        _write_pdf(pdf_path, pages)

        meta, _stdout = _run_extract(tmp_path, monkeypatch, [pdf_path], capsys)

        assert not meta.get("chapter_map_unreliable")
        assert meta["chapters_detected"] == 3
        assert [r["title"] for r in meta["chapter_ranges"]] == [
            "Chapter 1. Signals",
            "Chapter 2. Filters",
            "Chapter 3. Estimation",
        ]
