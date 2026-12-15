"""Leitura, edição e exportação das Skills geradas."""

from __future__ import annotations

import io
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import SKILLS_DIR


def _safe_skill_dir(slug: str) -> Path:
    target = (SKILLS_DIR / slug).resolve()
    if SKILLS_DIR not in target.parents:
        raise ValueError("Slug de skill inválido.")
    return target


def _safe_file_path(skill_dir: Path, rel_path: str) -> Path:
    target = (skill_dir / rel_path).resolve()
    if skill_dir not in target.parents and target != skill_dir:
        raise ValueError("Caminho de arquivo fora da pasta da skill.")
    return target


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
        stat = skill_md.stat()
        skills.append(
            {
                "slug": item.name,
                "path": str(item),
                "files": files,
                "file_count": len(files),
                "chapters_count": chapters_count,
                "updated_at": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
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


def save_skill_file(slug: str, rel_path: str, content: str) -> None:
    skill_dir = _safe_skill_dir(slug)
    file_path = _safe_file_path(skill_dir, rel_path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(content, encoding="utf-8")


def delete_skill(slug: str) -> bool:
    import shutil

    skill_dir = _safe_skill_dir(slug)
    if not skill_dir.exists():
        return False
    shutil.rmtree(skill_dir)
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
