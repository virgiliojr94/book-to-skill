"""Regression tests for multi-PDF page boundary preservation (Issue #458)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

import book_to_skill.config as config
import book_to_skill.utils as utils


def _write_synthetic_pdf(path: Path, page_texts: list[str]) -> Path:
    """Create a minimal valid multi-page PDF with extractable text on every page."""
    objects: list[bytes] = []

    def add_obj(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    font_id = add_obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    pages_placeholder_id = add_obj(b"")

    page_ids: list[int] = []
    for text in page_texts:
        escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        lines = escaped.splitlines()
        stream_parts = ["BT /F1 12 Tf 72 720 Td"]
        for idx, line in enumerate(lines):
            if idx > 0:
                stream_parts.append("0 -16 Td")
            stream_parts.append(f"({line}) Tj")
        stream_parts.append("ET")
        stream = "\n".join(stream_parts).encode("latin-1")
        content_id = add_obj(
            f"<< /Length {len(stream)} >>\nstream\n".encode("ascii")
            + stream
            + b"\nendstream"
        )
        page_id = add_obj(
            (
                f"<< /Type /Page /Parent {pages_placeholder_id} 0 R "
                f"/MediaBox [0 0 612 792] "
                f"/Resources << /Font << /F1 {font_id} 0 R >> >> "
                f"/Contents {content_id} 0 R >>"
            ).encode("ascii")
        )
        page_ids.append(page_id)

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[pages_placeholder_id - 1] = (
        f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("ascii")
    )
    catalog_id = add_obj(
        f"<< /Type /Catalog /Pages {pages_placeholder_id} 0 R >>".encode("ascii")
    )

    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj_num, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out.extend(f"{obj_num} 0 obj\n".encode("ascii"))
        out.extend(body)
        out.extend(b"\nendobj\n")

    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root {catalog_id} 0 R >>\n"
            f"startxref\n{xref_pos}\n%%EOF\n"
        ).encode("ascii")
    )
    path.write_bytes(bytes(out))
    return path


def _run_main(monkeypatch: pytest.MonkeyPatch, inputs: list[Path], out_dir: Path) -> tuple[str, dict]:
    monkeypatch.setattr(config, "OUTPUT_DIR", out_dir)
    monkeypatch.setattr(config, "OUTPUT_TEXT", out_dir / "full_text.txt")
    monkeypatch.setattr(config, "OUTPUT_META", out_dir / "metadata.json")
    monkeypatch.setattr(utils, "OUTPUT_DIR", out_dir)
    monkeypatch.setattr(utils, "OUTPUT_TEXT", out_dir / "full_text.txt")
    monkeypatch.setattr(utils, "OUTPUT_META", out_dir / "metadata.json")
    monkeypatch.setattr(
        sys,
        "argv",
        ["extract.py", *[str(p) for p in inputs], "--mode", "text", "--install-missing", "no"],
    )
    utils.main()
    text = (out_dir / "full_text.txt").read_text(encoding="utf-8")
    meta = json.loads((out_dir / "metadata.json").read_text(encoding="utf-8"))
    return text, meta


def test_pypdf_multi_pdf_preserves_page_boundary_both_orders(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    pytest.importorskip("pypdf")

    pdf_a = _write_synthetic_pdf(
        tmp_path / "alpha.pdf",
        [
            "Chapter 1 Alpha Start\nAlpha page one content.",
            "Alpha page two content.",
            "Alpha page three content.",
        ],
    )
    pdf_b = _write_synthetic_pdf(
        tmp_path / "beta.pdf",
        [
            "Chapter 2 Beta Start\nBeta page one content.",
            "Beta page two content.",
            "Beta page three content.",
            "Beta page four content.",
        ],
    )

    monkeypatch.setattr(utils, "extract_with_pdftotext", lambda _path: None)
    monkeypatch.setattr(utils, "extract_with_pdfminer", lambda _path: None)
    monkeypatch.setattr(utils, "looks_image_only", lambda _path: False)
    monkeypatch.setattr(utils, "prepare_dependencies", lambda *_args, **_kwargs: None)

    text_ab, meta_ab = _run_main(monkeypatch, [pdf_a, pdf_b], tmp_path / "out_ab")
    assert [s["extraction_method"] for s in meta_ab["sources"]] == ["pypdf", "pypdf"]
    assert meta_ab["pages"] == 7
    segs_ab = text_ab.split("\f")
    assert len(segs_ab) == 7
    assert [i for i, seg in enumerate(segs_ab, start=1) if "SOURCE: " in seg] == [1, 4]
    assert "Alpha page three content." in segs_ab[2]
    assert "Beta page one content." in segs_ab[3]

    without_boundary_ff = text_ab.replace("\n\f\n" + "=" * 80, "\n\n" + "=" * 80)
    assert utils._ground_check_lines(text_ab) == utils._ground_check_lines(without_boundary_ff)
    assert utils.chapter_line_ranges(text_ab, ["Chapter 1 Alpha Start", "Chapter 2 Beta Start"]) == (
        utils.chapter_line_ranges(without_boundary_ff, ["Chapter 1 Alpha Start", "Chapter 2 Beta Start"])
    )

    text_ba, meta_ba = _run_main(monkeypatch, [pdf_b, pdf_a], tmp_path / "out_ba")
    assert meta_ba["pages"] == 7
    segs_ba = text_ba.split("\f")
    assert len(segs_ba) == 7
    assert [i for i, seg in enumerate(segs_ba, start=1) if "SOURCE: " in seg] == [1, 5]
    assert "Beta page four content." in segs_ba[3]
    assert "Alpha page one content." in segs_ba[4]

    without_boundary_ff_ba = text_ba.replace("\n\f\n" + "=" * 80, "\n\n" + "=" * 80)
    assert utils._ground_check_lines(text_ba) == utils._ground_check_lines(without_boundary_ff_ba)


@pytest.mark.parametrize("backend", ["pdftotext", "pdfminer"])
def test_pdftotext_and_pdfminer_multi_pdf_output_unchanged(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, backend: str
):
    pdf_a = tmp_path / "a.pdf"
    pdf_b = tmp_path / "b.pdf"
    pdf_a.write_bytes(b"%PDF-1.4\n%%EOF\n")
    pdf_b.write_bytes(b"%PDF-1.4\n%%EOF\n")

    fake_pages = {
        str(pdf_a): "A page 1\n\fA page 2\n\fA page 3\n\f",
        str(pdf_b): "B page 1\n\fB page 2\n\fB page 3\n\f",
    }

    def fake_extract(input_path: Path, _mode: str, _install: str) -> dict:
        text = fake_pages[str(input_path)]
        return {
            "source_file": str(input_path),
            "filename": input_path.name,
            "format": "pdf",
            "extraction_method": backend,
            "fallback_reason": None,
            "file_size_mb": 0.01,
            "pages": 3,
            "pages_label": "pages",
            "chars": len(text),
            "words": len(text.split()),
            "estimated_tokens": utils.estimate_tokens(text),
            "images_dropped": 0,
            "text": text,
            "sha256": "0" * 64,
            "chapters_detected": 0,
            "chapters_method": "none",
            "chapter_headings_sample": [],
            "chapter_titles": [],
            "has_toc": False,
        }

    monkeypatch.setattr(utils, "extract_single_file", fake_extract)
    text, _meta = _run_main(monkeypatch, [pdf_a, pdf_b], tmp_path / f"out_{backend}")

    sep_a = f"\n\n{'=' * 80}\nSOURCE: a.pdf (Path: {pdf_a})\n{'=' * 80}\n\n"
    sep_b = f"\n\n{'=' * 80}\nSOURCE: b.pdf (Path: {pdf_b})\n{'=' * 80}\n\n"
    expected = (sep_a + fake_pages[str(pdf_a)] + sep_b + fake_pages[str(pdf_b)]).strip()
    assert text == expected
    assert len(text.split("\f")) == 6


def test_non_pdf_multi_source_does_not_inject_form_feed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    md_a = tmp_path / "one.md"
    md_b = tmp_path / "two.md"
    md_a.write_text("# One\n\nBody one.\n", encoding="utf-8")
    md_b.write_text("# Two\n\nBody two.\n", encoding="utf-8")

    monkeypatch.setattr(utils, "prepare_dependencies", lambda *_args, **_kwargs: None)
    text, _meta = _run_main(monkeypatch, [md_a, md_b], tmp_path / "out_md")
    assert "\f" not in text
