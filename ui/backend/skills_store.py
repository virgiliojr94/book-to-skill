"""Leitura, edição e exportação das Skills geradas."""

from __future__ import annotations

import io
import os
import re
import shutil
import stat
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import JOBS_DIR, SKILLS_DIR
from .core_bridge import QualityReport, delete_report, load_report, run_format_and_scan, save_report

STOPWORDS = {
    "como", "para", "sobre", "qual", "quais", "esse", "essa", "isso", "este", "esta",
    "com", "sem", "uma", "uns", "das", "dos", "que", "por", "mais", "menos", "pode",
    "what", "how", "about", "from", "with", "this", "that", "the", "and", "for",
    "como", "para", "sobre", "cual", "este", "esta", "con", "sin", "una", "los", "las",
}


def select_relevant_skill_context(
    slug: str, question: str, max_chars: int = 10000
) -> tuple[str, list[str]]:
    """Carrega SKILL.md + cheatsheet.md e seleciona até 2 capítulos sob demanda."""
    skill_dir = _safe_skill_dir(slug)
    if not skill_dir.is_dir():
        raise FileNotFoundError(f"Skill não encontrada: {slug}")

    sources: list[str] = []
    parts: list[str] = []
    remaining = max_chars

    for base_name, budget in (("SKILL.md", int(max_chars * 0.45)), ("cheatsheet.md", int(max_chars * 0.2))):
        fp = skill_dir / base_name
        if fp.is_file() and remaining > 400:
            text = fp.read_text(encoding="utf-8", errors="ignore").strip()
            if text:
                clipped = text[: min(budget, remaining)]
                parts.append(f"=== {base_name} ===\n{clipped}")
                sources.append(base_name)
                remaining -= len(clipped)

    chapters_dir = skill_dir / "chapters"
    if chapters_dir.is_dir() and remaining > 500:
        tokens = [
            tok for tok in re.findall(r"[a-zA-ZÀ-ÿ0-9]{3,}", question.lower())
            if tok not in STOPWORDS
        ]
        scored: list[tuple[int, Path, str]] = []
        for ch_file in sorted(chapters_dir.glob("*.md")):
            text = ch_file.read_text(encoding="utf-8", errors="ignore")
            haystack = (ch_file.name + "\n" + text[:4000]).lower()
            score = sum(haystack.count(tok) for tok in tokens) if tokens else 0
            # Bônus se a palavra aparece no título/nome do arquivo
            title_hay = ch_file.name.lower()
            score += sum(5 for tok in tokens if tok in title_hay)
            scored.append((score, ch_file, text))

        scored.sort(key=lambda item: item[0], reverse=True)
        picked = [item for item in scored if item[0] > 0][:2]
        if not picked and scored:
            picked = scored[:1]

        per_ch = max(800, remaining // max(1, len(picked)))
        for _, ch_file, text in picked:
            rel = f"chapters/{ch_file.name}"
            clipped = text.strip()[:per_ch]
            parts.append(f"=== {rel} ===\n{clipped}")
            sources.append(rel)

    return "\n\n".join(parts), sources


SAFE_SLUG_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")


def _safe_skill_dir(slug: str) -> Path:
    if not slug or not SAFE_SLUG_RE.fullmatch(slug):
        raise ValueError("Slug de skill inválido.")
    base = os.path.realpath(str(SKILLS_DIR))
    fullpath = os.path.realpath(os.path.normpath(os.path.join(base, slug)))
    if not fullpath.startswith(base + os.sep):
        raise ValueError("Slug de skill inválido.")
    return Path(fullpath)


def _safe_file_path(skill_dir: Path, rel_path: str) -> Path:
    base = os.path.realpath(str(skill_dir))
    fullpath = os.path.realpath(os.path.normpath(os.path.join(base, rel_path)))
    if not fullpath.startswith(base + os.sep):
        raise ValueError("Caminho de arquivo fora da pasta da skill.")
    return Path(fullpath)


def list_skills() -> list[dict[str, Any]]:
    """Lista todas as skills disponíveis no diretório de saída."""
    SKILLS_DIR.mkdir(parents=True, exist_ok=True)
    skills: list[dict[str, Any]] = []

    for item in sorted(SKILLS_DIR.iterdir()):
        if not item.is_dir():
            continue
        skill_md = item / "SKILL.md"
        if not skill_md.exists():
            continue

        files = [
            p.relative_to(item).as_posix()
            for p in sorted(item.rglob("*"))
            if p.is_file()
        ]
        chapters_count = sum(1 for f in files if f.startswith("chapters/"))
        stat_info = skill_md.stat()
        report = load_report(item.name)
        skills.append(
            {
                "slug": item.name,
                "path": str(item),
                "files": files,
                "file_count": len(files),
                "chapters_count": chapters_count,
                "updated_at": datetime.fromtimestamp(stat_info.st_mtime, tz=timezone.utc).isoformat(),
                "has_provenance": (item / "provenance.json").is_file(),
                # None = never checked by the Studio (e.g. copied in by hand)
                "gates_passed": report.get("passed") if report else None,
            }
        )

    skills.sort(key=lambda s: s["updated_at"], reverse=True)
    return skills


def get_skill_file(slug: str, rel_path: str) -> str:
    skill_dir = _safe_skill_dir(slug)
    file_path = _safe_file_path(skill_dir, rel_path)
    if not file_path.is_file():
        raise FileNotFoundError(f"Arquivo não encontrado: {rel_path}")
    return file_path.read_text(encoding="utf-8", errors="replace")


def save_skill_file(slug: str, rel_path: str, content: str) -> dict[str, Any]:
    """Save an edited file, then run the format validator and the injection scan
    again: a manual edit can break the frontmatter or a check that passed before."""
    skill_dir = _safe_skill_dir(slug)
    if not (skill_dir / "SKILL.md").is_file():
        raise FileNotFoundError(slug)
    file_path = _safe_file_path(skill_dir, rel_path)
    if file_path.suffix.lower() != ".md":
        raise ValueError("only_markdown")
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(content, encoding="utf-8")
    return recheck_skill(slug, kind="edit")


def recheck_skill(slug: str, kind: str = "recheck") -> dict[str, Any]:
    skill_dir = _safe_skill_dir(slug)
    report = QualityReport(slug=slug, kind=kind, gates=run_format_and_scan(skill_dir))
    save_report(report)
    return report.to_dict()


def get_quality(slug: str) -> dict[str, Any] | None:
    _safe_skill_dir(slug)
    return load_report(slug)


def delete_skill(slug: str) -> bool:
    skill_dir = _safe_skill_dir(slug)
    if not skill_dir.exists():
        return False
    shutil.rmtree(skill_dir)
    delete_report(slug)
    return True


def build_skill_zip(slug: str) -> bytes:
    """Empacota toda a árvore da skill (SKILL.md, chapters/, etc.) em ZIP."""
    skill_dir = _safe_skill_dir(slug)
    if not skill_dir.is_dir():
        raise FileNotFoundError(f"Skill não encontrada: {slug}")

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for file_path in sorted(skill_dir.rglob("*")):
            if file_path.is_file():
                arcname = f"{slug}/{file_path.relative_to(skill_dir).as_posix()}"
                zf.write(file_path, arcname=arcname)
    return buffer.getvalue()


# --------------------------------------------------------------------------
# Import of existing skills (Studio 0.1)
# --------------------------------------------------------------------------

IMPORT_MAX_FILES = 1_000
IMPORT_MAX_TOTAL_BYTES = 20 * 1024 * 1024  # same ceiling as scan_generated_skill.py


class ImportRejected(ValueError):
    """The archive is not an acceptable skill. ``report`` holds gate results when they ran."""

    def __init__(self, code: str, report: dict[str, Any] | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.report = report


def _skill_root_prefix(names: list[str]) -> str:
    """'' when SKILL.md is at the archive root, 'folder/' when it is one level down."""
    if "SKILL.md" in names:
        return ""
    tops = {n.split("/", 1)[0] for n in names if n}
    if len(tops) == 1:
        top = next(iter(tops))
        if f"{top}/SKILL.md" in names:
            return f"{top}/"
    raise ImportRejected("no_skill_md")


def import_skill_zip(archive_path: Path, requested_slug: str = "") -> dict[str, Any]:
    """Unpack a skill ZIP into a staging folder, run the format validator and the
    injection scan, and move it into the library only if both pass."""
    try:
        zf = zipfile.ZipFile(archive_path)
    except zipfile.BadZipFile as exc:
        raise ImportRejected("bad_zip") from exc
    with zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        if len(infos) > IMPORT_MAX_FILES:
            raise ImportRejected("too_many_files")
        if sum(i.file_size for i in infos) > IMPORT_MAX_TOTAL_BYTES:
            raise ImportRejected("too_large")
        names = []
        for info in infos:
            name = info.filename.replace("\\", "/")
            parts = name.split("/")
            if name.startswith("/") or ".." in parts or ":" in parts[0]:
                raise ImportRejected("unsafe_path")
            if stat.S_ISLNK(info.external_attr >> 16):
                raise ImportRejected("unsafe_path")
            names.append(name)
        prefix = _skill_root_prefix(names)
        base_name = prefix.rstrip("/") or archive_path.stem
        slug = re.sub(r"[^a-z0-9._-]+", "-", (requested_slug or base_name).lower()).strip("-.")[:64]
        if not slug or not SAFE_SLUG_RE.fullmatch(slug):
            raise ImportRejected("bad_slug")
        target = _safe_skill_dir(slug)
        if target.exists():
            raise ImportRejected("exists")

        staging_root = JOBS_DIR / f"import-{uuid.uuid4().hex[:12]}"
        staging_root.mkdir(parents=True)
        try:
            staging = _safe_file_path(staging_root, slug)
            staging.mkdir()
            for info, name in zip(infos, names):
                if not name.startswith(prefix):
                    continue
                rel = name[len(prefix):]
                if not rel:
                    continue
                dest = _safe_file_path(staging, rel)
                dest.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as src, open(dest, "wb") as out:
                    shutil.copyfileobj(src, out, length=1024 * 1024)
            report = QualityReport(slug=slug, kind="import", gates=run_format_and_scan(staging))
            if not report.passed:
                raise ImportRejected("gates_failed", report.to_dict())
            SKILLS_DIR.mkdir(parents=True, exist_ok=True)
            shutil.move(str(staging), str(target))
            save_report(report)
            return {"slug": slug, "quality": report.to_dict()}
        finally:
            shutil.rmtree(staging_root, ignore_errors=True)
