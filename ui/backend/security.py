"""Local access token for the Studio API.

Every ``/api/*`` request must carry the token in the ``X-B2S-Token`` header.
The browser gets it once from the address printed at startup
(``http://127.0.0.1:8090/#token=...``); the fragment never reaches the server
logs and the page keeps it in localStorage. ``EventSource`` and file downloads
cannot set headers, so GET requests may pass it as ``?token=`` instead.

The token is read from ``B2S_TOKEN`` when set, otherwise generated on first
start and stored in the Studio state folder with mode 0600.
"""

from __future__ import annotations

import hmac
import logging
import os
import secrets
from pathlib import Path

from .config import STATE_DIR

logger = logging.getLogger("book_to_skill_studio.security")

TOKEN_HEADER = "X-B2S-Token"
TOKEN_FILE = STATE_DIR / "token"
_cached: str | None = None


def _read_or_create(path: Path) -> str:
    if path.is_file():
        value = path.read_text(encoding="utf-8").strip()
        if len(value) >= 32:
            return value
    path.parent.mkdir(parents=True, exist_ok=True)
    value = secrets.token_urlsafe(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(value)
    return value


def get_token() -> str:
    global _cached
    if _cached is None:
        env_value = os.getenv("B2S_TOKEN", "").strip()
        if env_value and len(env_value) < 16:
            logger.warning("B2S_TOKEN is shorter than 16 characters; generating a token instead.")
            env_value = ""
        _cached = env_value or _read_or_create(TOKEN_FILE)
    return _cached


def token_matches(candidate: str | None) -> bool:
    if not candidate:
        return False
    return hmac.compare_digest(candidate.encode("utf-8"), get_token().encode("utf-8"))
