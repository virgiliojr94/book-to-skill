"""Interrupted-run reuse must verify the extraction OUTPUT, not just inputs.

Issue #259: ``reuse_is_safe()`` returned True when the extracted corpus was
missing, emptied, or replaced with unrelated content, because the source
fingerprints recorded by #224 only prove the INPUTS are unchanged. A completed
extraction now records ``output_text_sha256`` (the digest of the bytes written
to ``full_text.txt``), and the reuse check requires the corpus to exist as a
readable regular file under the recorded workdir and still hash to it.
"""

import hashlib
import json
import os
from pathlib import Path

import pytest

from book_to_skill.utils import _sha256_file, reuse_is_safe


def _write(tmp_path: Path, name: str, content: str) -> Path:
    p = tmp_path / name
    p.write_text(content, encoding="utf-8")
    return p


def _run_extraction(tmp_path, monkeypatch, sources):
    """Run the real CLI end-to-end into a fresh workdir.

    Returns (metadata dict, workdir Path) — the same shape a resumed run
    would read from disk. Follows test_fingerprint.py's monkeypatch pattern.
    """
    from book_to_skill.utils import main

    out_dir = tmp_path / "output"
    out_meta = out_dir / "metadata.json"
    monkeypatch.setenv("BOOK_SKILL_WORKDIR", str(out_dir))
    monkeypatch.setattr("book_to_skill.utils.OUTPUT_DIR", out_dir)
    monkeypatch.setattr("book_to_skill.utils.OUTPUT_TEXT", out_dir / "full_text.txt")
    monkeypatch.setattr("book_to_skill.utils.OUTPUT_META", out_meta)
    monkeypatch.setattr("book_to_skill.utils.prepare_dependencies", lambda *a: None)
    monkeypatch.setattr(
        "sys.argv",
        ["extract.py", *map(str, sources), "--mode", "text", "--install-missing", "no"],
    )

    main()
    return json.loads(out_meta.read_text(encoding="utf-8")), out_dir


def _inputs(metadata):
    """The (path, fingerprint) pairs a resumed run would pass in."""
    return [
        (Path(src["source_file"]), _sha256_file(src["source_file"]))
        for src in metadata["sources"]
    ]


# ---------------------------------------------------------------------------
# The completed extraction records the corpus digest
# ---------------------------------------------------------------------------


def test_completed_extraction_records_output_digest(tmp_path, monkeypatch):
    src = _write(tmp_path, "doc.txt", "Chapter 1: Synthetic\nBody text.\n" * 20)
    metadata, out_dir = _run_extraction(tmp_path, monkeypatch, [src])

    corpus = out_dir / "full_text.txt"
    assert metadata["output_text"] == str(corpus)
    assert metadata["output_text_sha256"] == hashlib.sha256(
        corpus.read_bytes()
    ).hexdigest()

    # Acceptance criterion: a complete matching corpus and matching input
    # hashes still resume.
    ok, reason = reuse_is_safe(_inputs(metadata), metadata, "text")
    assert ok, reason


def test_multi_chunk_corpus_digest_matches(tmp_path, monkeypatch):
    # _sha256_file reads in 1 MiB chunks; a truncating bug in the record or
    # verify path would go unnoticed on ~1 KB fixtures. Use a corpus larger
    # than two chunks (issue acceptance: multi-chunk output digest case).
    src = _write(tmp_path, "big.txt", "line of text\n" * 200_000)  # ~2.6 MB
    metadata, out_dir = _run_extraction(tmp_path, monkeypatch, [src])

    corpus = out_dir / "full_text.txt"
    assert corpus.stat().st_size > 2 << 20
    whole_file = hashlib.sha256(corpus.read_bytes()).hexdigest()
    assert metadata["output_text_sha256"] == whole_file
    assert _sha256_file(str(corpus)) == whole_file

    ok, reason = reuse_is_safe(_inputs(metadata), metadata, "text")
    assert ok, reason


# ---------------------------------------------------------------------------
# Missing, empty, truncated, replaced, unreadable corpora are refused
# ---------------------------------------------------------------------------


def test_missing_corpus_falls_back(tmp_path, monkeypatch):
    src = _write(tmp_path, "doc.txt", "Chapter 1: Synthetic\nBody.\n" * 20)
    metadata, out_dir = _run_extraction(tmp_path, monkeypatch, [src])

    (out_dir / "full_text.txt").unlink()
    ok, reason = reuse_is_safe(_inputs(metadata), metadata, "text")
    assert not ok
    assert "corpus" in reason
    assert "missing" in reason


def test_empty_corpus_falls_back(tmp_path, monkeypatch):
    # An emptied corpus keeps the same sources, so only the digest can catch
    # it. (A legitimately empty extraction would record the empty-input
    # digest and resume fine; here the recorded digest is non-empty.)
    src = _write(tmp_path, "doc.txt", "Chapter 1: Synthetic\nBody.\n" * 20)
    metadata, out_dir = _run_extraction(tmp_path, monkeypatch, [src])

    (out_dir / "full_text.txt").write_text("", encoding="utf-8")
    ok, reason = reuse_is_safe(_inputs(metadata), metadata, "text")
    assert not ok
    assert "sha256 mismatch" in reason


def test_truncated_corpus_falls_back(tmp_path, monkeypatch):
    src = _write(tmp_path, "doc.txt", "Chapter 1: Synthetic\nBody.\n" * 500)
    metadata, out_dir = _run_extraction(tmp_path, monkeypatch, [src])

    corpus = out_dir / "full_text.txt"
    original = corpus.read_bytes()
    corpus.write_bytes(original[: len(original) // 2])
    ok, reason = reuse_is_safe(_inputs(metadata), metadata, "text")
    assert not ok
    assert "sha256 mismatch" in reason


def test_same_length_replacement_falls_back(tmp_path, monkeypatch):
    # The issue's exact scenario: unrelated content of exactly the recorded
    # character length. A chars-only check would still accept this.
    src = _write(tmp_path, "doc.txt", "Chapter 1: Synthetic\nBody.\n" * 20)
    metadata, out_dir = _run_extraction(tmp_path, monkeypatch, [src])

    corpus = out_dir / "full_text.txt"
    original_length = len(corpus.read_text(encoding="utf-8"))
    replacement = ("R" * (original_length - 1)) + "\n"
    assert len(replacement) == original_length  # sanity: same character count
    corpus.write_text(replacement, encoding="utf-8")

    ok, reason = reuse_is_safe(_inputs(metadata), metadata, "text")
    assert not ok
    assert "sha256 mismatch" in reason


@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="root reads mode-000 files anyway",
)
def test_unreadable_corpus_falls_back(tmp_path, monkeypatch):
    src = _write(tmp_path, "doc.txt", "Chapter 1: Synthetic\nBody.\n" * 20)
    metadata, out_dir = _run_extraction(tmp_path, monkeypatch, [src])

    corpus = out_dir / "full_text.txt"
    corpus.chmod(0o000)
    try:
        ok, reason = reuse_is_safe(_inputs(metadata), metadata, "text")
        assert not ok
        assert "unreadable" in reason
    finally:
        corpus.chmod(0o600)


# ---------------------------------------------------------------------------
# The recorded output path is metadata, not truth: bound it to the workdir
# ---------------------------------------------------------------------------


def test_output_outside_workdir_rejected_without_reading(tmp_path, monkeypatch):
    src = _write(tmp_path, "doc.txt", "Chapter 1: Synthetic\nBody.\n" * 20)
    metadata, out_dir = _run_extraction(tmp_path, monkeypatch, [src])

    # A readable, digest-matching corpus OUTSIDE the workdir must still be
    # rejected: the boundary check runs before any read, so the helper never
    # turns into an arbitrary-path read (#259 acceptance criterion).
    elsewhere_dir = tmp_path / "elsewhere"
    elsewhere_dir.mkdir()
    elsewhere = elsewhere_dir / "full_text.txt"
    elsewhere.write_text((out_dir / "full_text.txt").read_text(encoding="utf-8"),
                         encoding="utf-8")
    metadata["output_text"] = str(elsewhere)
    metadata["output_text_sha256"] = _sha256_file(str(elsewhere))

    ok, reason = reuse_is_safe(_inputs(metadata), metadata, "text")
    assert not ok
    assert "outside the workdir" in reason

    # The same escape expressed with ".." inside the recorded path.
    metadata["output_text"] = str(out_dir / ".." / "elsewhere" / "full_text.txt")
    ok, reason = reuse_is_safe(_inputs(metadata), metadata, "text")
    assert not ok
    assert "outside the workdir" in reason


def test_output_directory_instead_of_file_rejected(tmp_path, monkeypatch):
    src = _write(tmp_path, "doc.txt", "Chapter 1: Synthetic\nBody.\n" * 20)
    metadata, out_dir = _run_extraction(tmp_path, monkeypatch, [src])

    # The recorded corpus path now names a directory: not a regular file.
    corpus = out_dir / "full_text.txt"
    corpus.unlink()
    corpus.mkdir()
    ok, reason = reuse_is_safe(_inputs(metadata), metadata, "text")
    assert not ok
    assert "corpus" in reason


# ---------------------------------------------------------------------------
# Legacy metadata cannot prove output integrity -> fresh extraction
# ---------------------------------------------------------------------------


def test_issue_repro_legacy_metadata_without_digest_is_rejected(tmp_path):
    # The issue's minimal reproduction, verbatim shape: unchanged sources,
    # recorded output path, no corpus on disk, no output digest. Before the
    # fix this returned (True, "workdir intact ..."); it must now refuse.
    source = _write(tmp_path, "book.txt", "Chapter 1: Synthetic\nVerify the source.\n")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    workdir = tmp_path / "work"
    workdir.mkdir()
    metadata = {
        "workdir": str(workdir),
        "output_text": str(workdir / "full_text.txt"),
        "extraction_mode": "text",
        "sources": [{"filename": source.name, "sha256": digest}],
    }
    ok, reason = reuse_is_safe([(source, digest)], metadata, "text")
    assert not ok
    assert "legacy" in reason
    assert "output_text_sha256" in reason


def test_legacy_metadata_without_output_path_is_rejected(tmp_path):
    source = _write(tmp_path, "book.txt", "Chapter 1: Synthetic\nBody.\n")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    workdir = tmp_path / "work"
    workdir.mkdir()
    corpus = workdir / "full_text.txt"
    corpus.write_text("Chapter 1: Synthetic\nBody.\n", encoding="utf-8")
    metadata = {
        "workdir": str(workdir),
        "output_text_sha256": _sha256_file(str(corpus)),
        "extraction_mode": "text",
        "sources": [{"filename": source.name, "sha256": digest}],
    }
    ok, reason = reuse_is_safe([(source, digest)], metadata, "text")
    assert not ok
    assert "legacy" in reason


# ---------------------------------------------------------------------------
# Existing input-change regressions keep their behavior and precedence
# ---------------------------------------------------------------------------


def test_source_mismatch_reported_before_corpus(tmp_path, monkeypatch):
    # When BOTH the sources changed and the corpus is gone, the reported
    # reason must still be the source one: the corpus check was added after
    # the existing checks, not in front of them (#259 acceptance criterion:
    # existing input-change, source-set and mode mismatches retain behavior).
    src_a = _write(tmp_path, "doc.txt", "Allow sharing.\n" + "x" * 500)
    metadata, out_dir = _run_extraction(tmp_path, monkeypatch, [src_a])

    src_b = _write(tmp_path, "doc.txt", "Avoid sharing.\n" + "x" * 500)
    assert src_a.stat().st_size == src_b.stat().st_size  # sanity: same size
    (out_dir / "full_text.txt").unlink()

    ok, reason = reuse_is_safe(
        [(src_b, _sha256_file(str(src_b)))], metadata, "text"
    )
    assert not ok
    assert "content changed" in reason


def test_mode_mismatch_reported_before_corpus(tmp_path, monkeypatch):
    src = _write(tmp_path, "doc.txt", "Chapter 1: Synthetic\nBody.\n" * 20)
    metadata, out_dir = _run_extraction(tmp_path, monkeypatch, [src])
    (out_dir / "full_text.txt").unlink()

    ok, reason = reuse_is_safe(_inputs(metadata), metadata, "technical")
    assert not ok
    assert "mode changed" in reason