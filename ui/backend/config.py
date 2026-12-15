"""Configurações centrais do book-to-skill-ui."""

from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"

# Diretórios padrão (mapeados como volumes no Docker ou locais fora dele)
BOOKS_DIR = Path(os.getenv("B2S_BOOKS_DIR", str(BASE_DIR / "data" / "books"))).resolve()
SKILLS_DIR = Path(os.getenv("B2S_SKILLS_DIR", str(BASE_DIR / "data" / "skills"))).resolve()
UPLOADS_DIR = Path(os.getenv("B2S_UPLOADS_DIR", str(BOOKS_DIR / "_uploads"))).resolve()
BOOK_TO_SKILL_REPO_DIR = Path(
    os.getenv("BOOK_TO_SKILL_DIR", str(BASE_DIR.parent))
).resolve()

SUPPORTED_EXTENSIONS = {
    ".pdf",
    ".epub",
    ".docx",
    ".md",
    ".markdown",
    ".txt",
    ".html",
    ".htm",
    ".rtf",
    ".mobi",
    ".azw3",
}

DEFAULT_PORT = int(os.getenv("PORT", "8080"))


def ensure_directories() -> None:
    """Garante que os diretórios de trabalho existam."""
    for directory in (BOOKS_DIR, SKILLS_DIR, UPLOADS_DIR):
        directory.mkdir(parents=True, exist_ok=True)
