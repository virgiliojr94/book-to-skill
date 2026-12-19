"""Gerenciador de autenticação OAuth via PTY (Claude / Codex) e chaves de API salvas."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import STATE_DIR
from .i18n import normalize_lang, t

logger = logging.getLogger("book_to_skill_studio.auth")

# Saved keys live in the Studio state folder (0700), never inside the skills
# library, so they cannot end up in an exported skill.
KEYS_FILE = STATE_DIR / "provider_keys.json"
ANSI_RE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")
URL_RE = re.compile(r"https://[^\s\"'<>]+")
DEVICE_CODE_RE = re.compile(r"\b([A-Z0-9]{4,5}-[A-Z0-9]{4,5})\b")


def load_saved_keys() -> dict[str, str]:
    if not KEYS_FILE.is_file():
        return {}
    try:
        data = json.loads(KEYS_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {str(k): str(v) for k, v in data.items() if v}
    except (OSError, ValueError):
        logger.warning("Saved provider keys file is unreadable; ignoring it.")
    return {}


def save_provider_key(provider: str, value: str, ui_language: str = "pt-BR") -> dict[str, str]:
    allowed = {"groq", "openai", "anthropic", "gemini", "ollama_url"}
    if provider not in allowed:
        raise ValueError("Provedor inválido.")
    clean = value.strip()
    if clean and provider != "ollama_url" and not clean.isascii():
        raise ValueError(t(ui_language, "invalid_key_chars"))
    if clean and provider == "ollama_url":
        from .providers import validate_ollama_url

        try:
            clean = validate_ollama_url(clean)
        except ValueError as exc:
            raise ValueError(t(ui_language, "invalid_ollama_url")) from exc

    KEYS_FILE.parent.mkdir(parents=True, exist_ok=True)
    current = load_saved_keys()
    if clean:
        current[provider] = clean
    else:
        current.pop(provider, None)

    fd, temp_name = tempfile.mkstemp(
        prefix=f"{KEYS_FILE.name}.",
        dir=KEYS_FILE.parent,
    )
    try:
        os.chmod(temp_name, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as key_file:
            fd = -1
            key_file.write(json.dumps(current, indent=2))
        os.replace(temp_name, KEYS_FILE)
    finally:
        if fd >= 0:
            os.close(fd)
        Path(temp_name).unlink(missing_ok=True)

    return current


def get_effective_key(provider: str, override: str = "") -> str:
    env_map = {
        "groq": "GROQ_API_KEY",
        "openai": "OPENAI_API_KEY",
        "anthropic": "ANTHROPIC_API_KEY",
        "gemini": "GEMINI_API_KEY",
        "ollama_url": "OLLAMA_BASE_URL",
    }
    if override and override.strip():
        return override.strip()
    saved = load_saved_keys()
    if saved.get(provider):
        return saved[provider].strip()
    env_name = env_map.get(provider, "")
    return os.getenv(env_name, "").strip() if env_name else ""


def check_cli_auth_status(provider: str) -> bool:
    """Verifica rapidamente se Claude ou Codex estão autenticados."""
    home = Path.home()
    if provider == "claude":
        if (home / ".claude" / ".credentials.json").exists():
            return True
        if shutil.which("claude"):
            try:
                proc = subprocess.run(
                    ["claude", "auth", "status"],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
                out = (proc.stdout + proc.stderr).lower()
                if '"loggedin": true' in out or "logged in" in out:
                    return True
            except (OSError, subprocess.SubprocessError):
                logger.debug("claude auth status probe failed", exc_info=True)
        return False

    if provider == "codex":
        if (home / ".codex" / "auth.json").exists():
            return True
        if shutil.which("codex"):
            try:
                proc = subprocess.run(
                    ["codex", "login", "status"],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
                out = (proc.stdout + proc.stderr).lower()
                if proc.returncode == 0 and "logged in" in out:
                    return True
            except (OSError, subprocess.SubprocessError):
                logger.debug("codex login status probe failed", exc_info=True)
        return False

    if provider == "gemini":
        gemini_dir = home / ".gemini"
        if (gemini_dir / "oauth_creds.json").exists() or (gemini_dir / "google_accounts.json").exists():
            return True
        return False

    return False


@dataclass
class OAuthSession:
    id: str
    provider: str
    ui_language: str = "pt-BR"
    status: str = "starting"  # starting | waiting_browser | completed | failed
    auth_url: str = ""
    device_code: str = ""
    needs_code_input: bool = False
    message: str = ""
    output: str = ""
    _master_fd: int | None = field(default=None, repr=False)
    _proc: subprocess.Popen[Any] | None = field(default=None, repr=False)
    _task: asyncio.Task[None] | None = field(default=None, repr=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "provider": self.provider,
            "status": self.status,
            "auth_url": self.auth_url,
            "device_code": self.device_code,
            "needs_code_input": self.needs_code_input,
            "message": self.message,
        }


class OAuthManager:
    def __init__(self) -> None:
        self.sessions: dict[str, OAuthSession] = {}

    def start(self, provider: str, ui_language: str = "pt-BR") -> OAuthSession:
        lang = normalize_lang(ui_language)
        if provider not in {"claude", "codex", "gemini"}:
            raise ValueError("Provedor OAuth não suportado.")

        binary = shutil.which(provider)
        if not binary:
            raise RuntimeError(t(lang, "oauth_cli_unavailable", provider=provider))

        # Encerra sessões antigas do mesmo provedor
        for old in list(self.sessions.values()):
            if old.provider == provider and old.status in {"starting", "waiting_browser"}:
                self._cleanup_session(old)

        session_id = uuid.uuid4().hex[:10]
        session = OAuthSession(
            id=session_id,
            provider=provider,
            ui_language=lang,
            needs_code_input=(provider in {"claude", "gemini"}),
            message=t(lang, "oauth_starting"),
        )
        self.sessions[session_id] = session
        session._task = asyncio.create_task(self._run_pty(session))
        return session

    def get(self, session_id: str) -> OAuthSession | None:
        return self.sessions.get(session_id)

    def submit_code(self, session_id: str, code: str) -> OAuthSession:
        session = self.sessions.get(session_id)
        if not session:
            raise KeyError("Sessão de login não encontrada.")
        if session._master_fd is None:
            raise RuntimeError(t(session.ui_language, "oauth_session_closed"))

        clean_code = code.strip()
        if not clean_code:
            raise ValueError(t(session.ui_language, "oauth_empty_code"))

        os.write(session._master_fd, (clean_code + "\n").encode("utf-8"))
        session.message = t(session.ui_language, "oauth_validating")
        return session

    def logout(self, provider: str) -> bool:
        if provider == "claude":
            if shutil.which("claude"):
                subprocess.run(["claude", "auth", "logout"], capture_output=True, timeout=10, check=False)
            cred = Path.home() / ".claude" / ".credentials.json"
            if cred.exists():
                cred.unlink(missing_ok=True)
            return True

        if provider == "codex":
            if shutil.which("codex"):
                subprocess.run(["codex", "logout"], capture_output=True, timeout=10, check=False)
            auth = Path.home() / ".codex" / "auth.json"
            if auth.exists():
                auth.unlink(missing_ok=True)
            return True

        if provider == "gemini":
            gemini_dir = Path.home() / ".gemini"
            for name in ("oauth_creds.json", "google_accounts.json"):
                target = gemini_dir / name
                if target.exists():
                    target.unlink(missing_ok=True)
            return True

        return False

    async def _run_pty(self, session: OAuthSession) -> None:
        try:
            import fcntl
            import pty
            import select
            import struct
            import termios
        except ImportError:
            session.status = "failed"
            session.message = t(session.ui_language, "oauth_linux_only")
            return

        if session.provider == "claude":
            cmd = ["claude", "auth", "login"]
        elif session.provider == "codex":
            cmd = ["codex", "login", "--device-auth"]
        else:
            # Garante auth OAuth pessoal no settings.json do Gemini CLI e abre no PTY interativo
            gemini_dir = Path.home() / ".gemini"
            gemini_dir.mkdir(parents=True, exist_ok=True)
            settings_path = gemini_dir / "settings.json"
            if not settings_path.exists():
                settings_path.write_text(
                    json.dumps({"security": {"auth": {"selectedType": "oauth-personal"}}}, indent=2),
                    encoding="utf-8",
                )
            cmd = ["gemini"]

        env = os.environ.copy()
        env["BROWSER"] = "echo"
        env["NO_BROWSER"] = "true"
        env["GOOGLE_GENAI_USE_GCA"] = "true"
        env["GEMINI_CLI_TRUST_WORKSPACE"] = "true"
        env["TERM"] = "xterm-256color"
        env["COLUMNS"] = "1000"
        env["LINES"] = "40"

        master_fd, slave_fd = pty.openpty()
        # Define 1000 colunas no PTY para nunca quebrar URLs longas de OAuth em várias linhas
        try:
            winsize = struct.pack("HHHH", 40, 1000, 0, 0)
            fcntl.ioctl(slave_fd, termios.TIOCSWINSZ, winsize)
        except OSError:
            # Cosmetic only: without it long OAuth URLs may wrap, which _parse_output handles.
            logger.debug("Could not set PTY window size", exc_info=True)
        session._master_fd = master_fd

        try:
            proc = subprocess.Popen(
                cmd,
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=slave_fd,
                env=env,
                close_fds=True,
            )
            session._proc = proc
        except OSError:
            logger.exception("Could not start the %s login process", session.provider)
            os.close(master_fd)
            os.close(slave_fd)
            session._master_fd = None
            session.status = "failed"
            session.message = t(session.ui_language, "oauth_failed")
            return
        finally:
            try:
                os.close(slave_fd)
            except OSError:
                # Already closed by the error branch above.
                logger.debug("slave fd already closed")

        def _read_chunk() -> bytes:
            r, _, _ = select.select([master_fd], [], [], 0.25)
            if r:
                try:
                    return os.read(master_fd, 4096)
                except OSError:
                    return b""
            return b""

        try:
            while True:
                chunk = await asyncio.to_thread(_read_chunk)
                if chunk:
                    text = ANSI_RE.sub("", chunk.decode("utf-8", errors="replace"))
                    session.output += text
                    self._parse_output(session)

                # Para o Gemini interativo, encerra assim que a credencial OAuth for gravada
                if session.provider == "gemini" and check_cli_auth_status("gemini"):
                    session.status = "completed"
                    session.message = t(session.ui_language, "oauth_completed")
                    break

                if proc.poll() is not None:
                    # Drena qualquer restante
                    leftover = await asyncio.to_thread(_read_chunk)
                    if leftover:
                        session.output += ANSI_RE.sub("", leftover.decode("utf-8", errors="replace"))
                        self._parse_output(session)
                    break

                await asyncio.sleep(0.1)

            if proc.returncode == 0 or check_cli_auth_status(session.provider):
                session.status = "completed"
                session.message = t(session.ui_language, "oauth_completed")
            else:
                session.status = "failed"
                lower_out = session.output.lower()
                if session.provider == "codex" and (
                    "security" in lower_out or "device code" in lower_out or "enable" in lower_out
                ):
                    session.auth_url = "https://chatgpt.com/#settings/Security"
                    session.message = t(session.ui_language, "oauth_codex_security")
                else:
                    session.message = t(session.ui_language, "oauth_failed")
        finally:
            self._cleanup_session(session)

    @staticmethod
    def _parse_output(session: OAuthSession) -> None:
        # Remove quebras de linha artificiais no meio de URLs longas
        unwrapped = re.sub(r"(\S)\r?\n(?=[A-Za-z0-9_\-=&%/?+.:~]+)", r"\1", session.output)
        urls = URL_RE.findall(unwrapped)
        if urls:
            preferred = [
                u for u in urls
                if any(k in u.lower() for k in ("oauth", "authorize", "device", "login", "auth"))
            ]
            candidate = (preferred[0] if preferred else urls[0]).rstrip(".,;)")
            # Para Claude e Gemini, só libera a URL quando contiver client_id completo
            if session.provider in {"claude", "gemini"} and "client_id=" not in candidate:
                return
            # Atualiza se encontrou uma URL mais completa
            if len(candidate) > len(session.auth_url):
                session.auth_url = candidate
                session.status = "waiting_browser"
                session.message = t(
                    session.ui_language,
                    "oauth_waiting_code" if session.needs_code_input else "oauth_waiting_device",
                )

        if session.provider == "codex" and not session.device_code:
            match = DEVICE_CODE_RE.search(session.output)
            if match:
                session.device_code = match.group(1)

    @staticmethod
    def _cleanup_session(session: OAuthSession) -> None:
        if session._proc and session._proc.poll() is None:
            try:
                session._proc.terminate()
            except OSError:
                logger.debug("Login process already gone", exc_info=True)
        if session._master_fd is not None:
            try:
                os.close(session._master_fd)
            except OSError:
                logger.debug("PTY already closed", exc_info=True)
            session._master_fd = None


oauth_manager = OAuthManager()
