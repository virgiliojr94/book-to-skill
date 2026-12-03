"""Tests for tools/write_skill_provenance.py (CORE-002, issue #379).

Uses only synthetic text fixtures created in tmp_path; no model, no network,
no copyrighted text.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from tools import scan_generated_skill, validate_skill  # noqa: E402
from tools.write_skill_provenance import (  # noqa: E402
    PROVENANCE_FILENAME,
    SCHEMA_VERSION,
    build_provenance,
    generator_version,
    main,
    write_provenance,
)

EXPECTED_TOP_KEYS = {
    "schema_version",
    "generator",
    "generated_on",
    "extraction_mode",
    "total_sources",
    "sources",
}
EXPECTED_SOURCE_KEYS = {"filename", "sha256", "format", "extraction_method"}


def _extract(tmp_path: Path, *files: Path) -> Path:
    """Run the real extractor on synthetic files; return its metadata.json."""
    workdir = tmp_path / "workdir"
    env = dict(os.environ, BOOK_SKILL_WORKDIR=str(workdir))
    result = subprocess.run(
        [sys.executable, str(ROOT_DIR / "scripts" / "extract.py"), *map(str, files)],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    return workdir / "metadata.json"


def _synthetic_sources(tmp_path: Path) -> list[Path]:
    src = tmp_path / "src"
    src.mkdir()
    first = src / "alpha.txt"
    second = src / "beta.txt"
    first.write_text(
        "Synthetic Book One\n\nChapter 1: Alpha\nAlpha placeholder text.\n",
        encoding="utf-8",
    )
    second.write_text(
        "Synthetic Book Two\n\nChapter 1: Beta\nBeta placeholder text.\n",
        encoding="utf-8",
    )
    return [first, second]


def _sha256_bytes(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_manifest_matches_extractor_fingerprints(tmp_path):
    files = _synthetic_sources(tmp_path)
    metadata_path = _extract(tmp_path, *files)

    skill_dir = tmp_path / "skill"
    skill_dir.mkdir()
    target = write_provenance(
        metadata_path, skill_dir, version="9.9.9", generated_on="2026-01-02"
    )

    assert target == skill_dir / PROVENANCE_FILENAME
    manifest = json.loads(target.read_text(encoding="utf-8"))
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))

    assert manifest["schema_version"] == SCHEMA_VERSION
    assert manifest["generator"] == {"name": "book-to-skill", "version": "9.9.9"}
    assert manifest["generated_on"] == "2026-01-02"
    assert manifest["extraction_mode"] == metadata["extraction_mode"]
    assert manifest["total_sources"] == len(files) == len(manifest["sources"])
    for entry, src_meta, src_file in zip(manifest["sources"], metadata["sources"], files):
        # Independent check: the recorded digest is the file's actual sha256,
        # and it is the same value the extractor stored in metadata.json.
        assert entry["sha256"] == src_meta["sha256"] == _sha256_bytes(src_file)
        assert entry["filename"] == src_file.name


def test_manifest_fields_are_minimal_and_path_free(tmp_path):
    metadata_path = _extract(tmp_path, *_synthetic_sources(tmp_path))
    skill_dir = tmp_path / "skill"
    skill_dir.mkdir()
    target = write_provenance(metadata_path, skill_dir, version="1.0.0", generated_on="2026-01-02")
    manifest = json.loads(target.read_text(encoding="utf-8"))

    assert set(manifest) == EXPECTED_TOP_KEYS
    assert len(manifest) <= 15
    for entry in manifest["sources"]:
        assert set(entry) == EXPECTED_SOURCE_KEYS
    # Local absolute paths must not leak into a shipped skill.
    assert str(tmp_path) not in target.read_text(encoding="utf-8")


def test_missing_or_invalid_fingerprint_is_rejected():
    good = {
        "extraction_mode": "text",
        "sources": [{"filename": "a.txt", "sha256": "0" * 64, "format": "txt"}],
    }
    assert build_provenance(good, version="1", generated_on="2026-01-02")["total_sources"] == 1

    no_hash = {"extraction_mode": "text", "sources": [{"filename": "a.txt"}]}
    with pytest.raises(ValueError, match="sha256"):
        build_provenance(no_hash, version="1", generated_on="2026-01-02")

    bad_hash = {"extraction_mode": "text", "sources": [{"filename": "a.txt", "sha256": "xyz"}]}
    with pytest.raises(ValueError, match="sha256"):
        build_provenance(bad_hash, version="1", generated_on="2026-01-02")

    with pytest.raises(ValueError, match="sources"):
        build_provenance({"extraction_mode": "text"}, version="1", generated_on="2026-01-02")


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes only")
def test_manifest_is_not_world_readable(tmp_path):
    metadata_path = _extract(tmp_path, *_synthetic_sources(tmp_path))
    skill_dir = tmp_path / "skill"
    skill_dir.mkdir()
    target = write_provenance(metadata_path, skill_dir, version="1.0.0", generated_on="2026-01-02")
    assert target.stat().st_mode & 0o077 == 0


def test_existing_symlink_is_replaced_not_followed(tmp_path):
    metadata_path = _extract(tmp_path, *_synthetic_sources(tmp_path))
    skill_dir = tmp_path / "skill"
    skill_dir.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("do not touch", encoding="utf-8")
    os.symlink(outside, skill_dir / PROVENANCE_FILENAME)

    write_provenance(metadata_path, skill_dir, version="1.0.0", generated_on="2026-01-02")

    assert outside.read_text(encoding="utf-8") == "do not touch"
    target = skill_dir / PROVENANCE_FILENAME
    assert not target.is_symlink()
    assert json.loads(target.read_text(encoding="utf-8"))["schema_version"] == SCHEMA_VERSION


def test_cli_reports_errors_without_traceback(tmp_path, capsys):
    bad_meta = tmp_path / "metadata.json"
    bad_meta.write_text(json.dumps({"sources": []}), encoding="utf-8")
    assert main([str(bad_meta), str(tmp_path)]) == 2
    assert "ERROR provenance not written" in capsys.readouterr().err
    assert not (tmp_path / PROVENANCE_FILENAME).exists()


def test_generator_version_reads_pyproject():
    text = (ROOT_DIR / "pyproject.toml").read_text(encoding="utf-8")
    expected = next(
        line.split('"')[1] for line in text.splitlines() if line.startswith("version")
    )
    assert generator_version() == expected


def test_skill_without_provenance_still_passes_gates(tmp_path):
    """provenance.json is optional: validate_skill and the scanner pass with or without it."""
    skill_dir = tmp_path / "skill"
    skill_dir.mkdir()
    (skill_dir / "SKILL.md").write_text(
        (ROOT_DIR / "SKILL.md").read_text(encoding="utf-8"), encoding="utf-8"
    )

    def gates_pass() -> bool:
        for lens in sorted(validate_skill.LENSES):
            errors, _ = validate_skill.audit(skill_dir / "SKILL.md", lens=lens)
            if errors:
                return False
        return scan_generated_skill.scan_generated_skill(skill_dir) == []

    assert gates_pass()

    metadata_path = _extract(tmp_path, *_synthetic_sources(tmp_path))
    write_provenance(metadata_path, skill_dir, version="1.0.0", generated_on="2026-01-02")
    assert (skill_dir / PROVENANCE_FILENAME).exists()
    assert gates_pass()
