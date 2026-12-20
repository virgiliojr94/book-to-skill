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
# Studio state (API token, provider keys, job work areas, gate reports).
# Kept outside SKILLS_DIR so the library holds only skills in the standard format.
STATE_DIR = Path(os.getenv("B2S_STATE_DIR", str(BASE_DIR / "data" / "studio"))).resolve()
JOBS_DIR = STATE_DIR / "jobs"
QUALITY_DIR = STATE_DIR / "quality"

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
# Local-only by default. The Docker image binds 0.0.0.0 inside the container and
# docker-compose publishes the port on 127.0.0.1 of the host only.
DEFAULT_HOST = os.getenv("B2S_HOST", "127.0.0.1")
# Address printed in the startup log (the host side of the Docker port mapping).
PUBLIC_URL = os.getenv("B2S_PUBLIC_URL", f"http://127.0.0.1:{DEFAULT_PORT}").rstrip("/")


def _int_env(name: str, default: int) -> int:
    try:
        return max(1, int(os.getenv(name, str(default))))
    except ValueError:
        return default


MAX_UPLOAD_BYTES = _int_env("B2S_MAX_UPLOAD_MB", 100) * 1024 * 1024
AGENT_TIMEOUT_SECONDS = _int_env("B2S_AGENT_TIMEOUT", 3600)
EXTRACT_TIMEOUT_SECONDS = _int_env("B2S_EXTRACT_TIMEOUT", 600)


def ensure_directories() -> None:
    """Garante que os diretórios de trabalho existam."""
    for directory in (BOOKS_DIR, SKILLS_DIR, UPLOADS_DIR, JOBS_DIR, QUALITY_DIR):
        directory.mkdir(parents=True, exist_ok=True)
    try:
        STATE_DIR.chmod(0o700)
    except OSError:
        # Best effort: some bind mounts do not allow chmod; the token file itself is 0600.
        pass
