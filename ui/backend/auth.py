"""Gerenciador de autenticação OAuth via PTY (Claude / Codex) e chaves de API salvas."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import SKILLS_DIR

KEYS_FILE = SKILLS_DIR / ".provider_keys.json"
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
    except Exception:
        pass
    return {}


def save_provider_key(provider: str, value: str) -> dict[str, str]:
    allowed = {"groq", "openai", "anthropic", "gemini", "ollama_url"}
    if provider not in allowed:
        raise ValueError("Provedor inválido.")
    clean = value.strip()
    if clean and provider != "ollama_url" and not clean.isascii():
        raise ValueError("A chave contém caracteres inválidos (ex.: acentos ou emojis). Cole apenas a chave pura.")

    KEYS_FILE.parent.mkdir(parents=True, exist_ok=True)
    current = load_saved_keys()
    if clean:
        current[provider] = clean
    else:
        current.pop(provider, None)
    KEYS_FILE.write_text(json.dumps(current, indent=2), encoding="utf-8")
    try:
        os.chmod(KEYS_FILE, 0o600)
    except Exception:
        pass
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
            except Exception:
                pass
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
            except Exception:
                pass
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
    status: str = "starting"  # starting | waiting_browser | completed | failed
    auth_url: str = ""
    device_code: str = ""
    needs_code_input: bool = False
    message: str = "Iniciando conexão..."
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

    def start(self, provider: str) -> OAuthSession:
        if provider not in {"claude", "codex", "gemini"}:
            raise ValueError("Provedor OAuth não suportado.")

        binary = shutil.which(provider)
        if not binary:
            raise RuntimeError(
                f"O aplicativo '{provider}' não está disponível neste container."
            )

        # Encerra sessões antigas do mesmo provedor
        for old in list(self.sessions.values()):
            if old.provider == provider and old.status in {"starting", "waiting_browser"}:
                self._cleanup_session(old)

        session_id = uuid.uuid4().hex[:10]
        session = OAuthSession(
            id=session_id,
            provider=provider,
            needs_code_input=(provider in {"claude", "gemini"}),
            message="Gerando link de autorização...",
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
            raise RuntimeError("A sessão já foi encerrada. Clique em Conectar novamente.")

        clean_code = code.strip()
        if not clean_code:
            raise ValueError("Cole o código exibido no navegador.")

        os.write(session._master_fd, (clean_code + "\n").encode("utf-8"))
        session.message = "Validando código de autorização..."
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
            session.message = "Login OAuth pela interface requer Linux/Docker."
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
        except Exception:
            pass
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
        except Exception as exc:
            os.close(master_fd)
            os.close(slave_fd)
            session._master_fd = None
            session.status = "failed"
            session.message = f"Não foi possível iniciar o login: {exc}"
            return
        finally:
            try:
                os.close(slave_fd)
            except OSError:
                pass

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
                    session.message = "Conta Google Gemini conectada com sucesso!"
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
                session.message = "Conta conectada com sucesso!"
            else:
                session.status = "failed"
                lower_out = session.output.lower()
                if session.provider == "codex" and (
                    "security" in lower_out or "device code" in lower_out or "enable" in lower_out
                ):
                    session.auth_url = "https://chatgpt.com/#settings/Security"
                    session.message = (
                        "Ative 'Login com código de dispositivo para Codex' nas Configurações de Segurança do ChatGPT "
                        "(use o botão abaixo) e depois clique em Conectar com ChatGPT novamente."
                    )
                else:
                    session.message = "Não foi possível concluir o login. Tente novamente."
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
                session.message = (
                    "Abra o link no navegador, autorize e cole o código abaixo."
                    if session.needs_code_input
                    else "Abra o link no navegador e digite o código exibido abaixo."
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
            except Exception:
                pass
        if session._master_fd is not None:
            try:
                os.close(session._master_fd)
            except OSError:
                pass
            session._master_fd = None


oauth_manager = OAuthManager()
