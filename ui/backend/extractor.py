"""Integração com o extrator oficial do book-to-skill e fallback local."""

from __future__ import annotations

from html.parser import HTMLParser
import json
import re
import subprocess
import sys
import zipfile
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any

from .config import BOOK_TO_SKILL_REPO_DIR, SUPPORTED_EXTENSIONS


class _HTMLTextExtractor(HTMLParser):
    """Extrai texto limpo de HTML/XHTML ignorando tags script e style sem regex."""

    def __init__(self) -> None:
        super().__init__()
        self._skip_depth = 0
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in {"script", "style"}:
            self._skip_depth += 1
        elif tag.lower() in {"p", "div", "br", "h1", "h2", "h3", "h4", "li", "tr"}:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in {"script", "style"} and self._skip_depth > 0:
            self._skip_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            self._parts.append(data)

    def get_text(self) -> str:
        return re.sub(r"\n{3,}", "\n\n", "".join(self._parts)).strip()


def _strip_html_to_text(raw_html: str) -> str:
    parser = _HTMLTextExtractor()
    parser.feed(raw_html)
    parser.close()
    return parser.get_text()

CHAPTER_RE = re.compile(
    r"^(?:#{1,3}\s+|(?:chapter|cap[ií]tulo|parte|part|section|se[çc][ãa]o|unit|m[óo]dulo)\s+[\divxlc]+[\.:–—\-]?\s*)(.+)$",
    re.IGNORECASE | re.MULTILINE,
)


@dataclass
class ChapterPreview:
    index: int
    title: str
    char_count: int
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
    raw_text: str = ""

    def to_public_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data.pop("raw_text", None)
        return data


def slugify(value: str) -> str:
    value = value.lower().strip()
    value = re.sub(r"[^\w\s-]", "", value)
    value = re.sub(r"[-\s_]+", "-", value).strip("-")
    return value[:64] or "book-skill"


def find_official_extractor() -> Path | None:
    """Localiza scripts/extract.py no repositório clonado do book-to-skill."""
    candidates = [
        BOOK_TO_SKILL_REPO_DIR / "scripts" / "extract.py",
        BOOK_TO_SKILL_REPO_DIR / "extract.py",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _run_official_extractor(source: Path, mode: str = "auto") -> dict[str, Any] | None:
    extractor = find_official_extractor()
    if not extractor:
        return None

    extract_mode = "technical" if mode == "technical" else "text"
    cmd = [
        sys.executable,
        str(extractor),
        str(source),
        "--mode",
        extract_mode,
        "--install-missing",
        "no",
        "--pdf-page-sidecar",
    ]

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return None

        stdout = proc.stdout
        text_match = re.search(r"Text\s*->\s*(.+)", stdout)
        meta_match = re.search(r"Meta\s*->\s*(.+)", stdout)
        pages_match = re.search(r"PDF pages\s*->\s*(.+)", stdout)

        if not text_match:
            return None

        text_path = Path(text_match.group(1).strip())
        if not text_path.is_file():
            return None

        raw_text = text_path.read_text(encoding="utf-8", errors="ignore")
        metadata: dict[str, Any] = {}
        if meta_match:
            meta_path = Path(meta_match.group(1).strip())
            if meta_path.is_file():
                try:
                    metadata = json.loads(meta_path.read_text(encoding="utf-8", errors="ignore"))
                except Exception:
                    metadata = {}

        pdf_pages_path = None
        if pages_match:
            candidate = Path(pages_match.group(1).strip())
            if candidate.is_file():
                pdf_pages_path = str(candidate)

        return {
            "raw_text": raw_text,
            "metadata": metadata,
            "pdf_pages_path": pdf_pages_path,
        }
    except Exception:
        return None


def _extract_plain_fallback(source: Path) -> tuple[str, int]:
    """Extrai texto de um arquivo ou pasta usando bibliotecas leves locais."""
    if source.is_dir():
        files = sorted(
            p for p in source.rglob("*")
            if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS
        )
        parts = []
        for f in files:
            txt, _ = _extract_single_file(f)
            if txt.strip():
                parts.append(f"# {f.stem}\n\n{txt.strip()}")
        return "\n\n".join(parts), len(files)

    text, count = _extract_single_file(source)
    return text, count


def _extract_single_file(file_path: Path) -> tuple[str, int]:
    ext = file_path.suffix.lower()

    if ext in {".md", ".markdown", ".txt", ".html", ".htm"}:
        content = file_path.read_text(encoding="utf-8", errors="ignore")
        if ext in {".html", ".htm"}:
            content = _strip_html_to_text(content)
        return content, 1

    if ext == ".pdf":
        # Tenta pypdf primeiro, depois pdfminer.six
        try:
            from pypdf import PdfReader  # type: ignore

            reader = PdfReader(str(file_path))
            pages = []
            for idx, page in enumerate(reader.pages, start=1):
                txt = page.extract_text() or ""
                pages.append(f"<!-- page:{idx} -->\n{txt}")
            return "\n\n".join(pages), 1
        except Exception:
            pass
        try:
            from pdfminer.high_level import extract_text  # type: ignore

            return extract_text(str(file_path)) or "", 1
        except Exception:
            return "", 1

    if ext == ".epub":
        try:
            with zipfile.ZipFile(file_path, "r") as zf:
                html_files = sorted(
                    n for n in zf.namelist()
                    if n.lower().endswith((".xhtml", ".html", ".htm"))
                )
                chunks = []
                for name in html_files:
                    raw = zf.read(name).decode("utf-8", errors="ignore")
                    clean = _strip_html_to_text(raw)
                    if clean:
                        chunks.append(clean)
                return "\n\n".join(chunks), 1
        except Exception:
            return "", 1

    if ext == ".docx":
        try:
            import docx  # type: ignore

            doc = docx.Document(str(file_path))
            return "\n\n".join(p.text for p in doc.paragraphs if p.text.strip()), 1
        except Exception:
            return "", 1

    return "", 1


def split_into_chapters(text: str, max_chapters: int = 30) -> list[tuple[ChapterPreview, str]]:
    """Detecta capítulos por cabeçalhos ou divide em blocos equilibrados."""
    if not text.strip():
        return []

    matches = list(CHAPTER_RE.finditer(text))
    sections: list[tuple[ChapterPreview, str]] = []

    if len(matches) >= 2:
        for i, match in enumerate(matches[:max_chapters]):
            start = match.start()
            end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            body = text[start:end].strip()
            if len(body) < 80:
                continue
            title = match.group(0).lstrip("#").strip()[:90]
            page_match = re.search(r"<!--\s*page:(\d+)\s*-->", body)
            page_num = int(page_match.group(1)) if page_match else None
            preview = ChapterPreview(
                index=len(sections) + 1,
                title=title,
                char_count=len(body),
                start_page=page_num,
                excerpt=re.sub(r"\s+", " ", body)[:180],
            )
            sections.append((preview, body))

    if not sections:
        # Fallback: blocos de ~12.000 caracteres
        chunk_size = 12000
        total_chunks = min(max_chapters, max(1, (len(text) + chunk_size - 1) // chunk_size))
        for idx in range(total_chunks):
            body = text[idx * chunk_size : (idx + 1) * chunk_size].strip()
            if not body:
                continue
            page_match = re.search(r"<!--\s*page:(\d+)\s*-->", body)
            page_num = int(page_match.group(1)) if page_match else None
            preview = ChapterPreview(
                index=idx + 1,
                title=f"Seção {idx + 1}",
                char_count=len(body),
                start_page=page_num,
                excerpt=re.sub(r"\s+", " ", body)[:180],
            )
            sections.append((preview, body))

    return sections


def inspect_source(source: Path, mode: str = "auto") -> InspectionResult:
    """Inspeciona arquivo/pasta e retorna capítulos detectados para revisão na UI."""
    official_result = _run_official_extractor(source, mode=mode)
    if official_result is not None:
        meta = official_result.get("metadata") or {}
        method = meta.get("extraction_method") or "oficial"
        pages = meta.get("pages")
        tokens_h = meta.get("estimated_tokens_human")
        extra_bits = [bit for bit in (f"{pages} págs" if pages else "", tokens_h or "") if bit]
        extractor_used = f"book-to-skill ({method}" + (f", {', '.join(extra_bits)}" if extra_bits else "") + ")"
        raw_text = official_result["raw_text"]
        file_count = int(meta.get("total_sources") or 1)
    else:
        extractor_used = "fallback local (Python)"
        raw_text, file_count = _extract_plain_fallback(source)

    chapter_pairs = split_into_chapters(raw_text)
    chapters = [pair[0] for pair in chapter_pairs]
    suggested_slug = slugify(source.stem if source.is_file() else source.name)

    return InspectionResult(
        source_path=str(source),
        source_name=source.name,
        suggested_slug=suggested_slug,
        file_count=file_count,
        extractor_used=extractor_used,
        total_chars=len(raw_text),
        chapters=chapters,
        raw_text=raw_text,
    )
