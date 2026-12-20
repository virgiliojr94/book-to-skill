"""API FastAPI da interface Book-to-Skill Studio."""

from __future__ import annotations

import logging
import os
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .adapters import InvalidModel
from .auth import oauth_manager, save_provider_key
from .config import (
    BOOKS_DIR,
    FRONTEND_DIR,
    JOBS_DIR,
    MAX_UPLOAD_BYTES,
    PUBLIC_URL,
    SKILLS_DIR,
    SUPPORTED_EXTENSIONS,
    UPLOADS_DIR,
    ensure_directories,
)
from .core_bridge import CoreError
from .extractor import inspect_source, slugify
from .i18n import normalize_lang, t
from .model_catalog import agent_models, provider_models
from .model_catalog import clear_cache as clear_model_cache
from .providers import chat_providers
from .runner import JobRequest, UnsupportedRunner, job_manager
from .security import TOKEN_HEADER, get_token, token_matches
from .skills_store import (
    ImportRejected,
    build_skill_zip,
    delete_skill,
    get_quality,
    get_skill_file,
    import_skill_zip,
    list_skills,
    recheck_skill,
    save_skill_file,
)

logger = logging.getLogger("book_to_skill_studio")

ensure_directories()

# Routes that receive files: the size limit is checked from Content-Length
# before the body is read, and again while streaming it to disk.
_UPLOAD_PATHS = {"/api/upload", "/api/skills/import"}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    token = get_token()
    # Printed once so the user can open the Studio. The token travels in the URL
    # fragment, which browsers never send to the server.
    print(f"\n  Book-to-Skill Studio: {PUBLIC_URL}/#token={token}\n", flush=True)
    yield


app = FastAPI(
    title="Book-to-Skill Studio",
    description="Local web interface for virgiliojr94/book-to-skill",
    version="0.1.0",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)


@app.middleware("http")
async def api_guard(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api/"):
        supplied = request.headers.get(TOKEN_HEADER)
        if not supplied and request.method == "GET":
            # EventSource and download links cannot send headers.
            supplied = request.query_params.get("token")
        if not token_matches(supplied):
            return JSONResponse({"detail": "unauthorized"}, status_code=401)
        if path in _UPLOAD_PATHS and request.method == "POST":
            length = request.headers.get("content-length")
            if length is None:
                return JSONResponse({"detail": "length_required"}, status_code=411)
            try:
                too_big = int(length) > MAX_UPLOAD_BYTES + 64 * 1024  # multipart overhead
            except ValueError:
                return JSONResponse({"detail": "bad_length"}, status_code=400)
            if too_big:
                return JSONResponse({"detail": "file_too_large"}, status_code=413)
    response = await call_next(request)
    if path == "/" or path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    return response


class InspectPayload(BaseModel):
    source_path: str
    extraction_mode: str = "auto"
    ui_language: str = "pt-BR"


class GeneratePayload(BaseModel):
    source_path: str
    slug: str = ""
    runner_mode: str = "cli_claude"
    extraction_mode: str = "auto"
    language: str = "pt-BR"
    ui_language: str = "pt-BR"
    selected_chapters: list[int] | None = None
    purpose: str = Field("", max_length=500)
    depth: str = "reference"
    model: str = Field("", max_length=80)


class SaveFilePayload(BaseModel):
    path: str = Field(..., min_length=1)
    content: str = Field(..., max_length=2 * 1024 * 1024)


class SkillChatPayload(BaseModel):
    question: str = Field(..., min_length=1, max_length=4000)
    history: list[dict[str, str]] = Field(default_factory=list)
    runner_mode: str = ""
    model: str = ""
    ui_language: str = "pt-BR"


class OAuthStartPayload(BaseModel):
    provider: str
    ui_language: str = "pt-BR"


class OAuthCodePayload(BaseModel):
    code: str


class SaveKeyPayload(BaseModel):
    provider: str
    value: str = ""
    ui_language: str = "pt-BR"


def _resolve_book_path(raw_path: str) -> Path:
    ensure_directories()
    base = os.path.realpath(str(BOOKS_DIR))
    raw_norm = raw_path.replace("\\", "/").strip()
    if raw_norm == base.replace("\\", "/") or raw_norm in ("", "."):
        return BOOKS_DIR
    for entry in BOOKS_DIR.rglob("*"):
        real_entry = os.path.realpath(str(entry))
        if not real_entry.startswith(base + os.sep):
            continue
        rel_entry = entry.relative_to(BOOKS_DIR).as_posix()
        if (
            raw_norm == rel_entry
            or raw_norm == str(entry).replace("\\", "/")
            or raw_norm == real_entry.replace("\\", "/")
        ):
            return entry
    raise HTTPException(status_code=404, detail="Arquivo ou pasta não encontrado.")


async def _save_upload(file: UploadFile, dest_dir: Path, name: str) -> tuple[Path, int]:
    """Stream an upload to disk in chunks, stopping at MAX_UPLOAD_BYTES."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=dest_dir, prefix=".upload-")
    size = 0
    try:
        with os.fdopen(fd, "wb") as out:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(status_code=413, detail="file_too_large")
                out.write(chunk)
        dest = dest_dir / name
        os.replace(tmp_name, dest)
        return dest, size
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


@app.get("/healthz", include_in_schema=False)
def healthz() -> dict[str, str]:
    """Container health check. Reveals nothing about the installation."""
    return {"status": "ok"}


@app.get("/api/health")
def api_health() -> dict[str, Any]:
    return {
        "status": "ok",
        "max_upload_mb": MAX_UPLOAD_BYTES // (1024 * 1024),
        "environment": job_manager.detect_environment(),
    }


@app.get("/api/models")
def api_models(agent: str = Query(""), provider: str = Query(""), refresh: bool = Query(False)) -> dict[str, Any]:
    """Live model list for the picker (agent CLI or Skill Chat provider)."""
    try:
        if agent:
            return agent_models(agent, refresh=refresh).to_dict()
        if provider:
            return provider_models(provider, refresh=refresh).to_dict()
    except ValueError:
        raise HTTPException(status_code=400, detail="unknown_target") from None
    raise HTTPException(status_code=400, detail="agent_or_provider_required")


@app.post("/api/auth/oauth/start")
async def api_oauth_start(payload: OAuthStartPayload) -> dict[str, Any]:
    lang = normalize_lang(payload.ui_language)
    if payload.provider not in {"claude", "codex", "gemini"}:
        raise HTTPException(status_code=400, detail="Provedor OAuth não suportado.")
    try:
        session = oauth_manager.start(payload.provider, ui_language=lang)
    except (ValueError, RuntimeError):
        logger.warning("OAuth start failed", exc_info=True)
        raise HTTPException(
            status_code=400, detail=t(lang, "oauth_cli_unavailable", provider=payload.provider)
        ) from None
    return session.to_dict()


@app.get("/api/auth/oauth/{session_id}")
def api_oauth_status(session_id: str) -> dict[str, Any]:
    session = oauth_manager.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Sessão de login não encontrada.")
    return session.to_dict()


@app.post("/api/auth/oauth/{session_id}/code")
def api_oauth_code(session_id: str, payload: OAuthCodePayload) -> dict[str, Any]:
    session = oauth_manager.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Sessão de login não encontrada.")
    try:
        session = oauth_manager.submit_code(session_id, payload.code)
    except (KeyError, ValueError, RuntimeError, OSError):
        logger.warning("OAuth code submission failed", exc_info=True)
        raise HTTPException(status_code=400, detail=t(session.ui_language, "oauth_failed")) from None
    return session.to_dict()


@app.post("/api/auth/logout")
def api_auth_logout(payload: OAuthStartPayload) -> dict[str, Any]:
    oauth_manager.logout(payload.provider)
    return {"logged_out": True, "provider": payload.provider}


@app.post("/api/auth/keys")
def api_save_key(payload: SaveKeyPayload) -> dict[str, Any]:
    lang = normalize_lang(payload.ui_language)
    if payload.provider not in {"groq", "openai", "anthropic", "gemini", "ollama_url"}:
        raise HTTPException(status_code=400, detail="Provedor inválido.")
    try:
        save_provider_key(payload.provider, payload.value, ui_language=lang)
        clear_model_cache()
    except ValueError:
        key = "invalid_ollama_url" if payload.provider == "ollama_url" else "invalid_key_chars"
        raise HTTPException(status_code=400, detail=t(lang, key)) from None
    return {"saved": True, "provider": payload.provider}


@app.get("/api/books")
def api_list_books() -> dict[str, Any]:
    ensure_directories()
    items: list[dict[str, Any]] = []
    for path in sorted(BOOKS_DIR.rglob("*")):
        if path.is_file() and path.suffix.lower() in SUPPORTED_EXTENSIONS:
            rel = path.relative_to(BOOKS_DIR).as_posix()
            items.append(
                {
                    "name": path.name,
                    "relative_path": rel,
                    "path": str(path),
                    "ext": path.suffix.lower(),
                    "size_bytes": path.stat().st_size,
                }
            )
    return {"books_dir": str(BOOKS_DIR), "items": items}


@app.post("/api/upload")
async def api_upload(file: UploadFile = File(...)) -> dict[str, Any]:
    ensure_directories()
    if not file.filename:
        raise HTTPException(status_code=400, detail="Nome de arquivo inválido.")

    ext = Path(file.filename).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Formato não suportado. Use: {', '.join(sorted(SUPPORTED_EXTENSIONS))}",
        )

    safe_name = f"{slugify(Path(file.filename).stem)}{ext}"
    dest, size = await _save_upload(file, UPLOADS_DIR, safe_name)
    return {
        "name": safe_name,
        "path": str(dest),
        "relative_path": dest.relative_to(BOOKS_DIR).as_posix(),
        "size_bytes": size,
    }


@app.post("/api/inspect")
def api_inspect(payload: InspectPayload) -> dict[str, Any]:
    lang = normalize_lang(payload.ui_language)
    target = _resolve_book_path(payload.source_path)
    try:
        result = inspect_source(target, mode=payload.extraction_mode)
    except CoreError as exc:
        logger.warning("Extraction failed for %s: %s", target.name, exc.detail)
        raise HTTPException(status_code=422, detail=t(lang, exc.public)) from None
    return result.to_public_dict()


@app.post("/api/jobs")
async def api_create_job(payload: GeneratePayload) -> dict[str, Any]:
    target = _resolve_book_path(payload.source_path)
    req = JobRequest(
        source_path=str(target),
        slug=payload.slug,
        runner_mode=payload.runner_mode,
        extraction_mode=payload.extraction_mode,
        language=payload.language,
        ui_language=payload.ui_language,
        selected_chapters=payload.selected_chapters,
        purpose=payload.purpose,
        depth=payload.depth,
        model=payload.model,
    )
    try:
        job = job_manager.start_job(req)
    except InvalidModel:
        raise HTTPException(
            status_code=400, detail=t(normalize_lang(payload.ui_language), "invalid_model")
        ) from None
    except UnsupportedRunner:
        raise HTTPException(
            status_code=400, detail=t(normalize_lang(payload.ui_language), "unsupported_runner")
        ) from None
    return job.to_dict()


@app.get("/api/jobs")
def api_list_jobs() -> dict[str, Any]:
    return {"jobs": job_manager.list_jobs()}


@app.get("/api/jobs/{job_id}")
def api_get_job(job_id: str) -> dict[str, Any]:
    job = job_manager.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job não encontrado.")
    return job.to_dict()


@app.get("/api/jobs/{job_id}/stream")
async def api_stream_job(job_id: str) -> StreamingResponse:
    return StreamingResponse(
        job_manager.subscribe(job_id),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.post("/api/jobs/{job_id}/cancel")
async def api_cancel_job(job_id: str) -> dict[str, Any]:
    cancelled = await job_manager.cancel_job(job_id)
    if not cancelled:
        raise HTTPException(
            status_code=400, detail="Job não pode ser cancelado ou não existe."
        )
    return {"cancelled": True, "job_id": job_id}


@app.get("/api/skills")
def api_list_skills() -> dict[str, Any]:
    return {"skills_dir": str(SKILLS_DIR), "skills": list_skills()}


@app.post("/api/skills/import")
async def api_import_skill(file: UploadFile = File(...), slug: str = Query("")) -> dict[str, Any]:
    if not file.filename or not file.filename.lower().endswith(".zip"):
        raise HTTPException(status_code=400, detail="zip_required")
    staging_dir = JOBS_DIR / "uploads"
    archive, _size = await _save_upload(file, staging_dir, f"import-{os.getpid()}-{id(file)}.zip")
    try:
        return import_skill_zip(archive, slug)
    except ImportRejected as exc:
        return JSONResponse({"detail": exc.code, "quality": exc.report}, status_code=400)
    finally:
        archive.unlink(missing_ok=True)


@app.get("/api/skills/{slug}/file")
def api_read_skill_file(slug: str, path: str = Query("SKILL.md")) -> dict[str, Any]:
    try:
        content = get_skill_file(slug, path)
    except (ValueError, FileNotFoundError):
        raise HTTPException(status_code=404, detail="Arquivo não encontrado.") from None
    return {"slug": slug, "path": path, "content": content}


@app.put("/api/skills/{slug}/file")
def api_save_skill_file(slug: str, payload: SaveFilePayload) -> dict[str, Any]:
    try:
        quality = save_skill_file(slug, payload.path, payload.content)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Skill não encontrada.") from None
    except ValueError:
        raise HTTPException(status_code=400, detail="Caminho de arquivo inválido.") from None
    return {"saved": True, "slug": slug, "path": payload.path, "quality": quality}


@app.get("/api/skills/{slug}/quality")
def api_skill_quality(slug: str) -> dict[str, Any]:
    try:
        return {"slug": slug, "quality": get_quality(slug)}
    except ValueError:
        raise HTTPException(status_code=400, detail="Slug de skill inválido.") from None


@app.post("/api/skills/{slug}/recheck")
def api_skill_recheck(slug: str) -> dict[str, Any]:
    try:
        return {"slug": slug, "quality": recheck_skill(slug)}
    except ValueError:
        raise HTTPException(status_code=400, detail="Slug de skill inválido.") from None


@app.delete("/api/skills/{slug}")
def api_delete_skill(slug: str) -> dict[str, Any]:
    try:
        deleted = delete_skill(slug)
    except ValueError:
        raise HTTPException(status_code=400, detail="Slug de skill inválido.") from None
    if not deleted:
        raise HTTPException(status_code=404, detail="Skill não encontrada.")
    return {"deleted": True, "slug": slug}


@app.post("/api/skills/{slug}/chat")
async def api_skill_chat(slug: str, payload: SkillChatPayload) -> dict[str, Any]:
    try:
        return await chat_providers.chat_with_skill(
            slug=slug,
            question=payload.question,
            history=payload.history,
            runner_mode=payload.runner_mode,
            model=payload.model,
            ui_language=payload.ui_language,
        )
    except (ValueError, FileNotFoundError):
        raise HTTPException(status_code=404, detail="Skill não encontrada.") from None
    except RuntimeError as exc:
        # Messages raised by providers.py are localized, user-facing texts.
        logger.info("Skill chat failed: %s", exc)
        raise HTTPException(status_code=400, detail=exc.args[0] if exc.args else "chat_failed") from None


@app.get("/api/skills/{slug}/download")
def api_download_skill(slug: str) -> Response:
    try:
        data = build_skill_zip(slug)
    except (ValueError, FileNotFoundError):
        raise HTTPException(status_code=404, detail="Skill não encontrada.") from None

    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{slug}-skill.zip"'},
    )


if FRONTEND_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


@app.get("/")
def serve_index() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "index.html")
