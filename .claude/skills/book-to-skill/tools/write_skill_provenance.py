#!/usr/bin/env python3
"""Write an optional provenance.json into a generated skill directory (Mode 1).

Copies the per-source fingerprints the extractor already records in
metadata.json (filename, sha256, format, extraction_method) and adds the
extraction mode, the generator version and the generation date. No hashing is
done here, no model is called, and no book prose is written. Stdlib only.

The file is metadata: SKILL.md and the chapter files never depend on it, so a
skill without provenance.json is still a valid skill.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

SCHEMA_VERSION = 1
PROVENANCE_FILENAME = "provenance.json"
GENERATOR_NAME = "book-to-skill"

_SHA256_RE = re.compile(r"[0-9a-f]{64}")
_VERSION_RE = re.compile(r'^version\s*=\s*"([^"]+)"', re.MULTILINE)
_REPO_ROOT = Path(__file__).resolve().parents[1]


def generator_version() -> str:
    """Version from the checkout's pyproject.toml, or "unknown" when absent."""
    try:
        text = (_REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    except OSError:
        return "unknown"
    match = _VERSION_RE.search(text)
    return match.group(1) if match else "unknown"


def _text_or_none(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def build_provenance(metadata: Any, *, version: str, generated_on: str) -> dict[str, Any]:
    """Build the manifest dict from a parsed metadata.json. Raises ValueError
    when a source has no valid sha256, because a manifest that cannot be
    traced back to the bytes it was built from is worse than none."""
    if not isinstance(metadata, dict):
        raise ValueError("metadata.json must contain a JSON object")
    raw_sources = metadata.get("sources")
    if not isinstance(raw_sources, list) or not raw_sources:
        raise ValueError("metadata.json has no sources[] fingerprints")

    sources: list[dict[str, Any]] = []
    for index, src in enumerate(raw_sources):
        if not isinstance(src, dict):
            raise ValueError(f"sources[{index}] is not an object")
        sha256 = src.get("sha256")
        if not isinstance(sha256, str) or not _SHA256_RE.fullmatch(sha256):
            raise ValueError(f"sources[{index}] has no valid sha256 fingerprint")
        sources.append(
            {
                "filename": _text_or_none(src.get("filename")),
                "sha256": sha256,
                "format": _text_or_none(src.get("format")),
                "extraction_method": _text_or_none(src.get("extraction_method")),
            }
        )

    return {
        "schema_version": SCHEMA_VERSION,
        "generator": {"name": GENERATOR_NAME, "version": version},
        "generated_on": generated_on,
        "extraction_mode": _text_or_none(metadata.get("extraction_mode")),
        "total_sources": len(sources),
        "sources": sources,
    }


def write_provenance(
    metadata_path: Path,
    skill_dir: Path,
    *,
    version: str | None = None,
    generated_on: str | None = None,
) -> Path:
    """Write skill_dir/provenance.json atomically.

    The payload goes to a temp file in the same directory and is moved into
    place with os.replace, so a pre-planted symlink at the target is replaced,
    never followed into a file outside the skill."""
    if not skill_dir.is_dir():
        raise ValueError(f"{skill_dir} is not a directory")
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    payload = build_provenance(
        metadata,
        version=version if version is not None else generator_version(),
        generated_on=(
            generated_on
            if generated_on is not None
            else datetime.now(timezone.utc).date().isoformat()
        ),
    )
    text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"

    target = skill_dir / PROVENANCE_FILENAME
    fd, tmp_name = tempfile.mkstemp(dir=skill_dir, prefix=".provenance-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        # mkstemp creates the file 0600 and os.replace keeps that mode: the
        # manifest is not made world-readable.
        os.replace(tmp_name, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise
    return target


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("metadata", help="Path to the extraction workdir metadata.json")
    parser.add_argument("skill_dir", help="Generated skill directory to write provenance.json into")
    args = parser.parse_args(argv)
    try:
        target = write_provenance(Path(args.metadata), Path(args.skill_dir))
    except (OSError, ValueError) as exc:
        print(f"ERROR provenance not written: {exc}", file=sys.stderr)
        return 2
    print(f"wrote {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
