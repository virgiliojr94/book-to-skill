"""Source inspection for the Studio, using only the official extractor.

Studio 0.1 shows what the core sees: chapter detection comes from the
``chapter_ranges`` that ``scripts/extract.py`` writes to ``metadata.json``.
There is no second extractor and no fallback. If the core cannot read a
document, the Studio reports the core's error.
"""

from __future__ import annotations

import re
import shutil
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .config import JOBS_DIR
from .core_bridge import run_extraction


@dataclass
class ChapterPreview:
    index: int
    title: str
    char_count: int
    start_line: int
    end_line: int
    start_page: int | None = None
    excerpt: str = ""


@dataclass
class InspectionResult:
    source_path: str
    source_name: str
    suggested_slug: str
    file_count: int
    extractor_used: str
    total_chars: int
    chapters: list[ChapterPreview]
    chapters_detected: int = 0
    chapters_method: str = "none"

    def to_public_dict(self) -> dict[str, Any]:
        return asdict(self)


def slugify(value: str) -> str:
    value = value.lower().strip()
    value = re.sub(r"[^\w\s-]", "", value)
    value = re.sub(r"[-\s_]+", "-", value).strip("-")
    return value[:64] or "book-skill"


# Download-site and format tags that end up in book file names but are not part
# of the book's name.
_FILENAME_NOISE = re.compile(
    r"\b(z-?lib(?:rary)?(?:\.org)?|libgen(?:\.\w+)?|lib-?gen|annas?-?archive|pdfdrive|ebook-?hunter|"
    r"it-?ebooks|oceanofpdf|epub|pdf|mobi|azw3?|ebook|retail|true-?pdf)\b",
    re.IGNORECASE,
)


def suggest_slug(file_stem: str) -> str:
    """A suggestion from the file name without site tags. The Studio prefers to
    leave the name empty so the agent names the skill from title and author."""
    cleaned = _FILENAME_NOISE.sub(" ", file_stem.replace("_", " "))
    cleaned = re.sub(r"[\(\[\{][^\)\]\}]*[\)\]\}]", " ", cleaned)  # "(z-lib.org)", "[2020]"
    return slugify(cleaned)


def inspect_source(source: Path, mode: str = "auto") -> InspectionResult:
    """Run the official extractor in a scratch folder and report its chapters.

    The scratch folder (which holds the extracted book text) is removed before
    returning; nothing from the book is kept by the inspection."""
    scratch = JOBS_DIR / f"inspect-{uuid.uuid4().hex[:12]}"
    try:
        result = run_extraction([source], mode, scratch / "work")
        meta = result.metadata
        chapters = [ChapterPreview(**c) for c in result.chapters()]
        method = meta.get("extraction_method") or "?"
        bits = [
            b
            for b in (f"{meta['pages']} págs" if meta.get("pages") else "", meta.get("estimated_tokens_human") or "")
            if b
        ]
        extractor_used = f"book-to-skill ({method}" + (f", {', '.join(bits)}" if bits else "") + ")"
        return InspectionResult(
            source_path=str(source),
            source_name=source.name,
            suggested_slug=suggest_slug(source.stem if source.is_file() else source.name),
            file_count=int(meta.get("total_sources") or 1),
            extractor_used=extractor_used,
            total_chars=int(meta.get("chars") or 0),
            chapters=chapters,
            chapters_detected=int(meta.get("chapters_detected") or 0),
            chapters_method=str(meta.get("chapters_method") or "none"),
        )
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
