"""Optional model providers for Skill Chat.

Skill Chat is a complement to the Studio: it answers questions using a skill
that already exists in the library. It never generates skills. Generation goes
through the official converter via the agent adapters in ``adapters.py``.

Moved from ``runner.py`` (original code by Joadson Rocha); the Ollama address is
now validated before any request is made.
"""

from __future__ import annotations

import ipaddress
import logging
import os
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from .auth import get_effective_key
from .i18n import normalize_lang, t

logger = logging.getLogger("book_to_skill_studio.providers")

DEFAULT_OLLAMA_URL = "http://host.docker.internal:11434"
_DEFAULT_OLLAMA_HOSTS = {"localhost", "127.0.0.1", "::1", "host.docker.internal"}


def allowed_ollama_hosts() -> set[str]:
    extra = os.getenv("B2S_OLLAMA_ALLOWED_HOSTS", "")
    return _DEFAULT_OLLAMA_HOSTS | {h.strip().lower() for h in extra.split(",") if h.strip()}


def validate_ollama_url(raw: str) -> str:
    """Return a normalized Ollama base URL or raise ValueError.

    Only http(s) to localhost, host.docker.internal or a host listed in
    B2S_OLLAMA_ALLOWED_HOSTS. No credentials, query or fragment. This keeps the
    server from being pointed at internal addresses such as cloud metadata."""
    value = (raw or "").strip()
    parts = urlsplit(value)
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise ValueError("invalid_ollama_url")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError("invalid_ollama_url")
    host = parts.hostname.lower()
    if host not in allowed_ollama_hosts():
        raise ValueError("invalid_ollama_url")
    try:
        port = parts.port
    except ValueError as exc:
        raise ValueError("invalid_ollama_url") from exc
    netloc = f"[{host}]" if _is_ipv6(host) else host
    if port:
        netloc += f":{port}"
    return f"{parts.scheme}://{netloc}{parts.path.rstrip('/')}"


def _is_ipv6(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).version == 6
    except ValueError:
        return False


@dataclass
class ChatRequest:
    runner_mode: str
    model: str = ""
    ui_language: str = "pt-BR"
    api_key: str = ""


class ChatProviders:
    @staticmethod
    def _clean_api_key(raw_key: str, provider_id: str, provider_label: str, lang: str = "pt-BR") -> str:
        key = get_effective_key(provider_id, raw_key)
        if not key:
            raise RuntimeError(t(lang, "key_missing", provider=provider_label))
        if not key.isascii():
            raise RuntimeError(t(lang, "key_non_ascii", provider=provider_label))
        return key

    @staticmethod
    def _raise_api_error(provider: str, resp: Any, lang: str = "pt-BR") -> None:
        if resp is None:
            raise RuntimeError(t(lang, "api_no_response", provider=provider))
        if resp.status_code < 400:
            return
        detail = resp.text[:300]
        try:
            payload = resp.json()
            if isinstance(payload, dict):
                err = payload.get("error")
                if isinstance(err, dict) and err.get("message"):
                    detail = str(err["message"])
                elif payload.get("message"):
                    detail = str(payload["message"])
        except ValueError:
            # Not JSON: keep the truncated text body as the detail.
            logger.debug("%s error body is not JSON", provider)

        if resp.status_code in (401, 403):
            raise RuntimeError(t(lang, "api_401", provider=provider))
        if resp.status_code == 429:
            raise RuntimeError(t(lang, "api_429", provider=provider))
        if resp.status_code == 404:
            raise RuntimeError(t(lang, "api_404", provider=provider, detail=detail))
        if resp.status_code >= 500:
            raise RuntimeError(t(lang, "api_5xx", provider=provider, code=resp.status_code))
        raise RuntimeError(t(lang, "api_other", provider=provider, detail=detail))

    async def _call_llm(self, req: ChatRequest, prompt: str) -> str:
        import httpx

        mode = req.runner_mode
        lang = normalize_lang(req.ui_language)
        try:
            async with httpx.AsyncClient(timeout=180.0) as client:
                if mode == "groq":
                    api_key = self._clean_api_key(req.api_key, "groq", "Groq", lang)
                    preferred = req.model.strip() or os.getenv("B2S_CHAT_GROQ_MODEL", "llama-3.3-70b-versatile")
                    candidates = [preferred]
                    if not req.model.strip():
                        for fallback in ("llama-3.1-8b-instant", "openai/gpt-oss-20b"):
                            if fallback not in candidates:
                                candidates.append(fallback)

                    last_resp = None
                    for model in candidates:
                        resp = await client.post(
                            "https://api.groq.com/openai/v1/chat/completions",
                            headers={"Authorization": f"Bearer {api_key}"},
                            json={
                                "model": model,
                                "temperature": 0.2,
                                "messages": [{"role": "user", "content": prompt}],
                            },
                        )
                        last_resp = resp
                        if resp.status_code == 200:
                            return resp.json()["choices"][0]["message"]["content"]
                        if resp.status_code != 404:
                            break
                    self._raise_api_error("Groq", last_resp, lang)

                if mode == "openai":
                    api_key = self._clean_api_key(req.api_key, "openai", "OpenAI", lang)
                    model = req.model.strip() or os.getenv("B2S_CHAT_OPENAI_MODEL", "gpt-4o-mini")
                    resp = await client.post(
                        "https://api.openai.com/v1/chat/completions",
                        headers={"Authorization": f"Bearer {api_key}"},
                        json={
                            "model": model,
                            "temperature": 0.2,
                            "messages": [{"role": "user", "content": prompt}],
                        },
                    )
                    self._raise_api_error("OpenAI", resp, lang)
                    return resp.json()["choices"][0]["message"]["content"]

                if mode == "anthropic":
                    api_key = self._clean_api_key(req.api_key, "anthropic", "Anthropic", lang)
                    model = req.model.strip() or os.getenv("B2S_CHAT_ANTHROPIC_MODEL", "claude-sonnet-5-5")
                    resp = await client.post(
                        "https://api.anthropic.com/v1/messages",
                        headers={
                            "x-api-key": api_key,
                            "anthropic-version": "2023-06-01",
                        },
                        json={
                            "model": model,
                            "max_tokens": 4096,
                            "messages": [{"role": "user", "content": prompt}],
                        },
                    )
                    self._raise_api_error("Anthropic", resp, lang)
                    content = resp.json().get("content", [])
                    return "".join(block.get("text", "") for block in content)

                if mode == "gemini":
                    api_key = self._clean_api_key(req.api_key, "gemini", "Google Gemini", lang)
                    preferred = req.model.strip() or os.getenv("B2S_CHAT_GEMINI_MODEL", "gemini-2.5-flash")
                    candidates = [preferred]
                    if not req.model.strip():
                        for fallback in ("gemini-2.5-flash-lite", "gemini-2.0-flash", "gemini-2.5-pro"):
                            if fallback not in candidates:
                                candidates.append(fallback)

                    async def _try_gemini_model(model_name: str) -> Any:
                        clean_name = model_name.removeprefix("models/")
                        url = f"https://generativelanguage.googleapis.com/v1beta/models/{clean_name}:generateContent"
                        return await client.post(
                            url,
                            params={"key": api_key},
                            json={
                                "contents": [{"parts": [{"text": prompt}]}],
                                "generationConfig": {"temperature": 0.2},
                            },
                        )

                    last_resp = None
                    for model in candidates:
                        resp = await _try_gemini_model(model)
                        last_resp = resp
                        if resp.status_code == 200:
                            data = resp.json()
                            parts = (
                                data.get("candidates", [{}])[0]
                                .get("content", {})
                                .get("parts", [])
                            )
                            return "".join(p.get("text", "") for p in parts)
                        if resp.status_code != 404:
                            break

                    # Auto-descoberta via ListModels caso os nomes padrão retornem 404
                    if last_resp is not None and last_resp.status_code == 404 and not req.model.strip():
                        list_resp = await client.get(
                            "https://generativelanguage.googleapis.com/v1beta/models",
                            params={"key": api_key},
                        )
                        if list_resp.status_code == 200:
                            models_list = list_resp.json().get("models", [])
                            excluded_tokens = (
                                "embedding", "tts", "audio", "image", "imagen",
                                "veo", "aqa", "robotics", "computer-use", "live",
                            )
                            supported = [
                                m.get("name", "")
                                for m in models_list
                                if "generateContent" in (m.get("supportedGenerationMethods") or [])
                                and "gemini" in (m.get("name") or "").lower()
                                and not any(tok in (m.get("name") or "").lower() for tok in excluded_tokens)
                            ]
                            # Prioriza modelos 'flash' de texto mais recentes (evitando preview/exp quando houver estável)
                            supported.sort(
                                key=lambda n: (
                                    0 if "flash" in n.lower() else 1,
                                    0 if "preview" not in n.lower() and "exp" not in n.lower() else 1,
                                    0 if "lite" not in n.lower() else 1,
                                ),
                            )
                            for discovered in supported[:5]:
                                if discovered.removeprefix("models/") in candidates:
                                    continue
                                resp = await _try_gemini_model(discovered)
                                last_resp = resp
                                if resp.status_code == 200:
                                    data = resp.json()
                                    parts = (
                                        data.get("candidates", [{}])[0]
                                        .get("content", {})
                                        .get("parts", [])
                                    )
                                    return "".join(p.get("text", "") for p in parts)
                                if resp.status_code not in (400, 404):
                                    break

                    self._raise_api_error("Google Gemini", last_resp, lang)

                if mode == "ollama":
                    try:
                        base_url = validate_ollama_url(
                            get_effective_key("ollama_url") or DEFAULT_OLLAMA_URL
                        )
                    except ValueError as exc:
                        raise RuntimeError(t(lang, "invalid_ollama_url")) from exc
                    model = req.model.strip() or os.getenv("B2S_CHAT_OLLAMA_MODEL", "llama3.1")
                    resp = await client.post(
                        f"{base_url}/api/generate",
                        json={"model": model, "prompt": prompt, "stream": False},
                    )
                    self._raise_api_error("Ollama", resp, lang)
                    return resp.json().get("response", "")
        except httpx.ConnectError as exc:
            if mode == "ollama":
                raise RuntimeError(t(lang, "ollama_connect_err")) from exc
            raise RuntimeError(t(lang, "network_connect_err")) from exc
        except httpx.TimeoutException as exc:
            raise RuntimeError(t(lang, "timeout_err")) from exc

        raise RuntimeError(t(lang, "unsupported_mode", mode=mode))


    async def chat_with_skill(
        self,
        slug: str,
        question: str,
        history: list[dict[str, str]],
        runner_mode: str = "",
        model: str = "",
        ui_language: str = "pt-BR",
    ) -> dict[str, Any]:
        from .skills_store import select_relevant_skill_context

        lang = normalize_lang(ui_language)
        mode = (runner_mode or "").strip()

        # Se não informado ou local_only, escolhe automaticamente o primeiro provedor de API configurado
        if not mode or mode == "local_only" or mode.startswith("cli_"):
            for candidate in ("gemini", "groq", "anthropic", "openai", "ollama"):
                if candidate == "ollama" and get_effective_key("ollama_url"):
                    mode = "ollama"
                    break
                if candidate != "ollama" and get_effective_key(candidate):
                    mode = candidate
                    break
            else:
                mode = "groq"

        max_ctx = 9000 if mode == "groq" else 18000
        context_text, sources = select_relevant_skill_context(slug, question, max_chars=max_ctx)

        lang_label = {
            "pt-BR": "Português (Brasil)",
            "en-US": "English",
            "es-ES": "Español",
        }.get(lang, "Português (Brasil)")

        history_lines = []
        for turn in history[-6:]:
            role = "Usuário" if turn.get("role") == "user" else "Assistente"
            content = str(turn.get("content", "")).strip()[:600]
            if content:
                history_lines.append(f"{role}: {content}")
        history_block = "\n".join(history_lines)

        prompt = (
            f"Você é um tutor especialista baseado exclusivamente na Skill '{slug}'.\n"
            f"Responda sempre em {lang_label}, de forma clara, prática e estruturada em Markdown.\n"
            f"Cite os conceitos, regras e capítulos da Skill quando aplicável.\n\n"
            f"--- CONTEÚDO CARREGADO SOB DEMANDA ---\n{context_text}\n"
        )
        if history_block:
            prompt += f"\n--- HISTÓRICO RECENTE ---\n{history_block}\n"
        prompt += f"\n--- PERGUNTA DO USUÁRIO ---\n{question.strip()}\n"

        req = ChatRequest(runner_mode=mode, model=model, ui_language=lang)
        answer = await self._call_llm(req, prompt)
        return {"answer": answer.strip(), "sources": sources, "provider": mode}



chat_providers = ChatProviders()
