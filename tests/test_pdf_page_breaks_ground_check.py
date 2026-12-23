"""End to end: a text-mode PDF keeps its page breaks for the fidelity gate (#425).

`tools/ground_check.py` splits `full_text.txt` on form feeds and only accepts a
claim's terms on a page that overlaps the claim's chapter span. Two things have
to hold for that to work on a converted PDF:

* the extractor must keep the form feeds pdftotext writes between pages, and
* the `chapter_ranges` in `metadata.json` must number lines the way
  `ground_check` does, or the spans drift by one line per page break.

The book here is a synthetic four-page PDF built in the test (no fixture file,
no copyrighted text): chapter 1 on pages 1-2, chapter 2 on pages 3-4.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parent.parent
FF = "\f"

PAGES = [
    ["Chapter 1. Backups", "A backup that was never restored is a hope.", "Rotate the media every week."],
    ["Label every tape with a date.", "Keep one copy outside the building."],
    ["Chapter 2. Alarms", "The Quorum Siren rule pages two people before a manager."],
    ["Silence an alarm only with a ticket.", "Review the list every month."],
]

needs_pdftotext = pytest.mark.skipif(
    shutil.which("pdftotext") is None,
    reason="needs pdftotext (poppler-utils), the first extractor of the PDF text chain",
)

sys.path.insert(0, str(ROOT / "tools"))
import ground_check  # noqa: E402

from book_to_skill.parsers.pdf import clean_pdftotext  # noqa: E402
from book_to_skill.utils import chapter_line_ranges  # noqa: E402


def _write_pdf(path, pages):
    """Minimal PDF 1.4 with one page object per entry and one text line per string."""

    def esc(s):
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    objs = ["<< /Type /Catalog /Pages 2 0 R >>", None,
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for lines in pages:
        body = "BT /F1 12 Tf 72 720 Td 18 TL " + " ".join(f"({esc(ln)}) Tj T*" for ln in lines) + " ET"
        objs.append(f"<< /Length {len(body)} >>\nstream\n{body}\nendstream")
        content = len(objs)
        objs.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {content} 0 R "
            "/Resources << /Font << /F1 3 0 R >> >> >>"
        )
        kids.append(len(objs))
    objs[1] = f"<< /Type /Pages /Count {len(kids)} /Kids [{' '.join(f'{k} 0 R' for k in kids)}] >>"
    out = "%PDF-1.4\n"
    offsets = []
    for number, obj in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{obj}\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n"
    out += "".join(f"{offset:010d} 00000 n \n" for offset in offsets)
    out += f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    path.write_bytes(out.encode("latin-1"))


def _run(args, env=None):
    return subprocess.run(
        [sys.executable, *map(str, args)], cwd=ROOT, env=env, capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=120,
    )


def test_cleaned_pages_and_chapter_ranges_agree_without_pdftotext():
    """Line and page contract on pdftotext-shaped text, for runners without poppler."""
    raw = "".join("\n".join(lines) + "\n\f" for lines in PAGES)
    text = clean_pdftotext(raw)
    assert text.count(FF) == len(PAGES)  # one per page, as pdftotext writes them
    page_ranges = ground_check._page_line_ranges(text.split(FF))
    ranges = chapter_line_ranges(text, ["Chapter 1. Backups", "Chapter 2. Alarms"])
    assert [(r["start_line"], r["end_line"]) for r in ranges] == [
        (page_ranges[0][0], page_ranges[1][1]),
        (page_ranges[2][0], page_ranges[3][1]),
    ]
    # The same numbers address the headings with `sed -n 'N,Mp'` (SKILL.md Step 2.6).
    sed_lines = text.split("\n")
    for r in ranges:
        assert sed_lines[r["start_line"] - 1].strip() == r["title"]
    # A word hyphenated across a page break stays split: rejoining it would
    # drop the form feed and merge two pages.
    hyphenated = clean_pdftotext("Intro\nthe exam-\n\fple here.\n\fMore.\n\fEnd.\n\f")
    assert hyphenated.count(FF) == 4


@pytest.fixture(scope="module")
def extracted(tmp_path_factory):
    base = tmp_path_factory.mktemp("pdf_page_breaks")
    pdf = base / "book.pdf"
    _write_pdf(pdf, PAGES)
    env = os.environ.copy()
    env["BOOK_SKILL_WORKDIR"] = str(base / "work")
    result = _run([ROOT / "scripts" / "extract.py", pdf, "--mode", "text", "--install-missing", "no"], env)
    assert result.returncode == 0, result.stdout + result.stderr
    full_text = base / "work" / "full_text.txt"
    meta = json.loads((base / "work" / "metadata.json").read_text(encoding="utf-8"))
    skill = base / "skill"
    skill.mkdir()
    (skill / "SKILL.md").write_text("# synthetic\n", encoding="utf-8")
    return base, full_text, meta, skill


def _ground(base, full_text, meta, skill, chapter, terms):
    chapters = {
        f"{number:02d}": {"start": r["start_line"], "end": r["end_line"], "title": r["title"]}
        for number, r in enumerate(meta["chapter_ranges"], 1)
    }
    claim = {"id": "c1", "chapter": chapter, "claim": "synthetic", "terms": terms}
    grounding = base / f"grounding-{chapter}-{terms[0].replace(' ', '_')}.json"
    grounding.write_text(json.dumps({"chapters": chapters, "claims": [claim]}), encoding="utf-8")
    return _run([ROOT / "tools" / "ground_check.py", skill, "--source", full_text, "--grounding", grounding])


@needs_pdftotext
def test_full_text_keeps_one_form_feed_per_page_break(extracted):
    _, full_text, meta, _ = extracted
    assert meta["pages"] == len(PAGES)
    assert full_text.read_text(encoding="utf-8").count(FF) == len(PAGES) - 1


@needs_pdftotext
def test_chapter_ranges_match_ground_check_line_numbers(extracted):
    _, full_text, meta, _ = extracted
    text = full_text.read_text(encoding="utf-8")
    page_ranges = ground_check._page_line_ranges(text.split(FF))
    ranges = meta["chapter_ranges"]
    assert [r["title"] for r in ranges] == ["Chapter 1. Backups", "Chapter 2. Alarms"]
    # In ground_check's numbering, chapter 1 opens on page 1 (below the SOURCE
    # banner) and ends with page 2; chapter 2 is exactly pages 3-4.
    assert page_ranges[0][0] <= ranges[0]["start_line"] <= page_ranges[0][1]
    assert ranges[0]["end_line"] == page_ranges[1][1]
    assert (ranges[1]["start_line"], ranges[1]["end_line"]) == (page_ranges[2][0], page_ranges[3][1])
    # The same numbers address the headings with `sed -n 'N,Mp'` (SKILL.md Step 2.6).
    sed_lines = text.split("\n")
    for r in ranges:
        assert sed_lines[r["start_line"] - 1].strip() == r["title"]


@needs_pdftotext
def test_ground_check_flags_a_term_from_another_chapter(extracted):
    result = _ground(*extracted, chapter="01", terms=["Quorum Siren"])
    assert result.returncode == 1, result.stdout + result.stderr
    assert "WRONG_CHAPTER" in result.stdout


@needs_pdftotext
def test_ground_check_accepts_the_term_in_its_own_chapter(extracted):
    result = _ground(*extracted, chapter="02", terms=["Quorum Siren"])
    assert result.returncode == 0, result.stdout + result.stderr
