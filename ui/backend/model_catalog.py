"""Live model lists for the model picker.

The list comes from the agent CLI or the provider API whenever one can answer,
so the user picks from models that exist today. A short list in the code is
kept only as a fallback and is labelled as such in the response.

Sources, per target:

* Claude Code login   - the CLI's documented aliases (opus, sonnet, haiku), which
                        the CLI resolves to the newest version itself. With
                        B2S_AGENT_USE_API_KEY=1 and a key: Anthropic ``/v1/models``.
* Codex               - ``codex debug models`` (the catalog the CLI sees). With
                        the API-key opt-in, OpenAI ``/v1/models`` as a second try.
* Gemini CLI          - Google ``v1beta/models`` when a Gemini key is available.
* Skill Chat keys     - each provider's own model-list endpoint (Anthropic,
                        OpenAI, Gemini, Groq, Ollama ``/api/tags``).

When neither the CLI nor a key can list models, the community catalog at
models.dev (MIT) is used before the code's fallback list. models.dev also gives
each model's per-token price and marks retired models, which are hidden.

Prior art followed here, not code copied:
* OpenClaw (MIT): provider catalogs listed live and cached, failed discovery
  keeps the saved or built-in rows, non-text ids (embed, tts, ...) hidden, and
  native harnesses such as Codex asked for their own catalog.
* OmniRoute (MIT): models.dev as the shared source of prices and status, with
  its provider ids (openai, anthropic, google, groq).
* PicoClaw (MIT): OpenAI-compatible ``/models`` and Ollama ``/api/tags`` for
  fetching, and fetched lists offered to the user to pick from.

Listing models does not spend tokens. Results are cached for a few minutes.
Errors are reported as short codes, never as exception text.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable

from .adapters import ADAPTERS, use_api_keys_for_agents
from .auth import get_effective_key
from .providers import DEFAULT_OLLAMA_URL, validate_ollama_url

logger = logging.getLogger("book_to_skill_studio.models")

CACHE_SECONDS = 600
MODELS_DEV_CACHE_SECONDS = 6 * 3600
HTTP_TIMEOUT = 10.0
# models.dev provider id for each Studio target.
MODELS_DEV_PROVIDER = {
    "cli_claude": "anthropic",
    "anthropic": "anthropic",
    "cli_codex": "openai",
    "openai": "openai",
    "cli_gemini": "google",
    "gemini": "google",
    "groq": "groq",
}
_models_dev_cache: tuple[float, dict[str, Any] | None, str | None] | None = None
_MAX_MODELS = 40
_cache: dict[tuple[str, str], tuple[float, "ModelList"]] = {}

# Ids that are not text models a coding agent or the chat can use.
_EXCLUDE = re.compile(
    r"embed|tts|audio|whisper|transcri|dall-e|image|imagen|veo|moderation|realtime|"
    r"search|aqa|robotics|computer-use|live|guard|vision-preview",
    re.IGNORECASE,
)


@dataclass
class ModelEntry:
    id: str
    label: str = ""
    tier: str = ""  # strongest | balanced | lighter | "" when it cannot be derived
    # USD per million tokens, from models.dev; None when unknown.
    cost_input: float | None = None
    cost_output: float | None = None


@dataclass
class ModelList:
    target: str
    source: str  # cli | cli_aliases | provider_api | models_dev | fallback
    models: list[ModelEntry] = field(default_factory=list)
    error: str | None = None
    billing: str = "login"  # login | api_key
    prices_from: str | None = None  # "models.dev" when costs were attached
    fetched_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def derive_tier(model_id: str) -> str:
    """Relative hint only where the name itself says it (no prices)."""
    name = model_id.lower()
    if "opus" in name or name.endswith("-pro") or "-pro-" in name:
        return "strongest"
    if "haiku" in name or "flash-lite" in name or name.endswith("-lite"):
        return "lighter"
    if "sonnet" in name or "flash" in name:
        return "balanced"
    return ""


def _entries(ids: list[tuple[str, str]]) -> list[ModelEntry]:
    seen: set[str] = set()
    out: list[ModelEntry] = []
    for model_id, label in ids:
        model_id = model_id.strip()
        if not model_id or model_id in seen or _EXCLUDE.search(model_id):
            continue
        seen.add(model_id)
        out.append(ModelEntry(id=model_id, label=label or "", tier=derive_tier(model_id)))
    return out[:_MAX_MODELS]


# ---------------------------------------------------------------------------
# Provider APIs (model listing only)
# ---------------------------------------------------------------------------


class ListError(RuntimeError):
    """``code`` is a short, safe description such as http_401 or timeout."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _get_json(url: str, headers: dict[str, str] | None = None, params: dict[str, str] | None = None) -> Any:
    import httpx

    try:
        resp = httpx.get(url, headers=headers or {}, params=params or {}, timeout=HTTP_TIMEOUT)
    except httpx.TimeoutException as exc:
        raise ListError("timeout") from exc
    except httpx.HTTPError as exc:
        raise ListError("network") from exc
    if resp.status_code >= 400:
        raise ListError(f"http_{resp.status_code}")
    try:
        return resp.json()
    except ValueError as exc:
        raise ListError("unparseable") from exc


def list_anthropic(key: str) -> list[ModelEntry]:
    data = _get_json(
        "https://api.anthropic.com/v1/models",
        headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
        params={"limit": "100"},
    )
    return _entries([(m.get("id", ""), m.get("display_name", "")) for m in data.get("data", [])])


def list_openai(key: str) -> list[ModelEntry]:
    data = _get_json("https://api.openai.com/v1/models", headers={"Authorization": f"Bearer {key}"})
    ids = sorted((m.get("id", "") for m in data.get("data", [])), reverse=True)
    return _entries([(i, "") for i in ids if i.startswith(("gpt-", "o", "codex"))])


def list_gemini(key: str) -> list[ModelEntry]:
    data = _get_json("https://generativelanguage.googleapis.com/v1beta/models", params={"key": key, "pageSize": "100"})
    rows = []
    for m in data.get("models", []):
        if "generateContent" not in (m.get("supportedGenerationMethods") or []):
            continue
        name = str(m.get("name", "")).removeprefix("models/")
        if name.startswith("gemini"):
            rows.append((name, m.get("displayName", "")))
    return _entries(rows)


def list_groq(key: str) -> list[ModelEntry]:
    data = _get_json("https://api.groq.com/openai/v1/models", headers={"Authorization": f"Bearer {key}"})
    return _entries([(m.get("id", ""), "") for m in data.get("data", [])])


def list_ollama(base_url: str) -> list[ModelEntry]:
    base = validate_ollama_url(base_url)
    data = _get_json(f"{base}/api/tags")
    return _entries([(m.get("name", ""), "") for m in data.get("models", [])])


PROVIDER_LISTERS: dict[str, Callable[[str], list[ModelEntry]]] = {
    "anthropic": list_anthropic,
    "openai": list_openai,
    "gemini": list_gemini,
    "groq": list_groq,
}


# ---------------------------------------------------------------------------
# models.dev (community catalog: prices, status, and a list when nothing else answers)
# ---------------------------------------------------------------------------


def models_dev_enabled() -> bool:
    return os.getenv("B2S_MODELS_DEV", "1").strip().lower() not in {"0", "false", "no", "off"}


def models_dev_data() -> tuple[dict[str, Any] | None, str | None]:
    """The whole catalog (cached for hours) or (None, error code)."""
    global _models_dev_cache
    if not models_dev_enabled():
        return None, "disabled"
    now = time.time()
    if _models_dev_cache and now - _models_dev_cache[0] < MODELS_DEV_CACHE_SECONDS:
        return _models_dev_cache[1], _models_dev_cache[2]
    url = os.getenv("B2S_MODELS_DEV_URL", "https://models.dev/api.json")
    try:
        data = _get_json(url)
        result: tuple[dict[str, Any] | None, str | None] = (data if isinstance(data, dict) else None, None)
        if result[0] is None:
            result = (None, "unparseable")
    except ListError as exc:
        result = (None, exc.code)
    _models_dev_cache = (now, result[0], result[1])
    return result


def _models_dev_provider(target: str) -> dict[str, Any]:
    data, _error = models_dev_data()
    provider = MODELS_DEV_PROVIDER.get(target)
    if not data or not provider:
        return {}
    models = (data.get(provider) or {}).get("models") or {}
    return models if isinstance(models, dict) else {}


def _is_retired(info: dict[str, Any]) -> bool:
    return str(info.get("status") or "").lower() in {"deprecated", "retired", "disabled"}


def enrich(target: str, models: list[ModelEntry]) -> tuple[list[ModelEntry], bool]:
    """Attach models.dev prices and hide models it marks as retired."""
    catalog = _models_dev_provider(target)
    if not catalog:
        return models, False
    kept: list[ModelEntry] = []
    priced = False
    for entry in models:
        info = catalog.get(entry.id)
        if isinstance(info, dict):
            if _is_retired(info):
                continue
            cost = info.get("cost") or {}
            if isinstance(cost.get("input"), (int, float)) and isinstance(cost.get("output"), (int, float)):
                entry.cost_input, entry.cost_output = float(cost["input"]), float(cost["output"])
                priced = True
            if not entry.label and isinstance(info.get("name"), str):
                entry.label = info["name"]
        kept.append(entry)
    return kept, priced


def list_models_dev(target: str) -> list[ModelEntry]:
    catalog = _models_dev_provider(target)
    if not catalog:
        _data, error = models_dev_data()
        raise ListError(f"models_dev_{error or 'empty'}")
    rows = [
        (model_id, info.get("name", "") if isinstance(info.get("name"), str) else "")
        for model_id, info in catalog.items()
        if isinstance(info, dict) and not _is_retired(info) and _is_text_model(info)
    ]
    rows.sort(key=lambda r: str((catalog[r[0]] or {}).get("release_date") or ""), reverse=True)
    entries = _entries(rows)
    if not entries:
        raise ListError("models_dev_empty")
    return entries


def _is_text_model(info: dict[str, Any]) -> bool:
    out = ((info.get("modalities") or {}).get("output")) or ["text"]
    return "text" in out


def _finish(result: ModelList) -> ModelList:
    """Prices and retired-model filtering, for every list that names real ids."""
    if result.source in {"cli", "provider_api", "models_dev", "fallback"}:
        result.models, priced = enrich(result.target, result.models)
        if priced:
            result.prices_from = "models.dev"
    return result


# ---------------------------------------------------------------------------
# Codex CLI
# ---------------------------------------------------------------------------


def _find_model_ids(node: Any, out: list[tuple[str, str]]) -> None:
    """`codex debug models` prints the catalog as JSON; its exact shape is not
    documented, so collect every object that names a model id."""
    if isinstance(node, dict):
        model_id = next((node[k] for k in ("slug", "id", "model") if isinstance(node.get(k), str)), None)
        if model_id:
            label = node.get("display_name") or node.get("displayName") or ""
            out.append((model_id, label if isinstance(label, str) else ""))
        for value in node.values():
            if isinstance(value, (dict, list)):
                _find_model_ids(value, out)
    elif isinstance(node, list):
        for item in node:
            _find_model_ids(item, out)


def list_codex_cli() -> list[ModelEntry]:
    if not shutil.which("codex"):
        raise ListError("cli_not_installed")
    try:
        proc = subprocess.run(
            ["codex", "debug", "models"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired as exc:
        raise ListError("timeout") from exc
    except OSError as exc:
        raise ListError("cli_failed") from exc
    if proc.returncode != 0:
        raise ListError("cli_failed")
    try:
        data = json.loads(proc.stdout)
    except ValueError as exc:
        raise ListError("unparseable") from exc
    rows: list[tuple[str, str]] = []
    _find_model_ids(data, rows)
    entries = _entries(rows)
    if not entries:
        raise ListError("empty")
    return entries


# ---------------------------------------------------------------------------
# Public entry points
# ---------------------------------------------------------------------------


def _fallback(target: str, error: str | None, billing: str) -> ModelList:
    """models.dev first, then the short list in the code (labelled as fallback)."""
    try:
        return ModelList(target=target, source="models_dev", models=list_models_dev(target), error=error, billing=billing)
    except ListError:
        pass
    adapter = ADAPTERS.get(target)
    models = [ModelEntry(id=m.id, tier=m.tier) for m in adapter.models] if adapter else []
    return ModelList(target=target, source="fallback", models=models, error=error, billing=billing)


def _cached(key: tuple[str, str], refresh: bool, build: Callable[[], ModelList]) -> ModelList:
    now = time.time()
    hit = _cache.get(key)
    if hit and not refresh and now - hit[0] < CACHE_SECONDS:
        return hit[1]
    result = build()
    _cache[key] = (now, result)
    return result


def agent_models(agent_id: str, refresh: bool = False) -> ModelList:
    if agent_id not in ADAPTERS:
        raise ValueError("unknown_agent")
    return _cached(("agent", agent_id), refresh, lambda: _finish(_build_agent_models(agent_id)))


def _build_agent_models(agent_id: str) -> ModelList:
    api_keys = use_api_keys_for_agents()
    billing = "api_key" if api_keys else "login"
    error: str | None = None

    if agent_id == "cli_claude":
        key = get_effective_key("anthropic") if api_keys else ""
        if key:
            try:
                return ModelList(agent_id, "provider_api", list_anthropic(key), billing=billing)
            except ListError as exc:
                error = exc.code
        # With a subscription login there is no list endpoint; the CLI's aliases
        # always point to the newest model of each family.
        adapter = ADAPTERS[agent_id]
        models = [ModelEntry(id=m.id, tier=m.tier) for m in adapter.models]
        return ModelList(agent_id, "cli_aliases", models, error=error, billing=billing)

    if agent_id == "cli_codex":
        try:
            return ModelList(agent_id, "cli", list_codex_cli(), billing=billing)
        except ListError as exc:
            error = exc.code
        key = get_effective_key("openai") if api_keys else ""
        if key:
            try:
                return ModelList(agent_id, "provider_api", list_openai(key), error=error, billing=billing)
            except ListError as exc:
                error = exc.code
        return _fallback(agent_id, error, billing)

    if agent_id == "cli_gemini":
        key = get_effective_key("gemini")
        if key:
            try:
                return ModelList(agent_id, "provider_api", list_gemini(key), billing=billing)
            except ListError as exc:
                error = exc.code
        else:
            error = "no_key_for_listing"
        return _fallback(agent_id, error, billing)

    return _fallback(agent_id, None, billing)


def provider_models(provider: str, refresh: bool = False) -> ModelList:
    """Models for Skill Chat, listed with the saved key of that provider."""
    if provider not in {*PROVIDER_LISTERS, "ollama"}:
        raise ValueError("unknown_provider")
    return _cached(("provider", provider), refresh, lambda: _finish(_build_provider_models(provider)))


def _build_provider_models(provider: str) -> ModelList:
    try:
        if provider == "ollama":
            models = list_ollama(get_effective_key("ollama_url") or DEFAULT_OLLAMA_URL)
        else:
            key = get_effective_key(provider)
            if not key:
                return ModelList(provider, "provider_api", [], error="no_key", billing="api_key")
            models = PROVIDER_LISTERS[provider](key)
        return ModelList(provider, "provider_api", models, billing="api_key")
    except ListError as exc:
        return ModelList(provider, "provider_api", [], error=exc.code, billing="api_key")
    except ValueError:
        return ModelList(provider, "provider_api", [], error="invalid_ollama_url", billing="api_key")


def clear_cache() -> None:
    global _models_dev_cache
    _cache.clear()
    _models_dev_cache = None
