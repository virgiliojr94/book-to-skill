"""API FastAPI da interface Book-to-Skill Studio."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .auth import oauth_manager, save_provider_key
from .config import (
    BOOKS_DIR,
    FRONTEND_DIR,
    SKILLS_DIR,
    SUPPORTED_EXTENSIONS,
    UPLOADS_DIR,
    ensure_directories,
)
from .extractor import inspect_source, slugify
from .runner import JobRequest, job_manager
from .skills_store import (
    build_skill_zip,
    delete_skill,
    get_skill_file,
    list_skills,
    save_skill_file,
)

ensure_directories()

app = FastAPI(
    title="Book-to-Skill Studio",
    description="Interface Web Dockerizada para virgiliojr94/book-to-skill",
    version="1.0.0",
)


@app.middleware("http")
async def no_cache_static(request, call_next):
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


class InspectPayload(BaseModel):
    source_path: str
    extraction_mode: str = "auto"


class GeneratePayload(BaseModel):
    source_path: str
    slug: str = ""
    runner_mode: str = "groq"
    extraction_mode: str = "auto"
    language: str = "pt-BR"
    ui_language: str = "pt-BR"
    include_page_evidence: bool = True
    selected_chapters: list[int] | None = None
    model: str = ""
    api_key: str = ""
    ollama_url: str = ""


class SaveFilePayload(BaseModel):
    path: str = Field(..., min_length=1)
    content: str


class SkillChatPayload(BaseModel):
    question: str = Field(..., min_length=1)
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


@app.get("/api/health")
def api_health() -> dict[str, Any]:
    return {
        "status": "ok",
        "books_dir": str(BOOKS_DIR),
        "skills_dir": str(SKILLS_DIR),
        "environment": job_manager.detect_environment(),
    }


@app.post("/api/auth/oauth/start")
async def api_oauth_start(payload: OAuthStartPayload) -> dict[str, Any]:
    try:
        session = oauth_manager.start(payload.provider, ui_language=payload.ui_language)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return session.to_dict()


@app.get("/api/auth/oauth/{session_id}")
def api_oauth_status(session_id: str) -> dict[str, Any]:
    session = oauth_manager.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Sessão de login não encontrada.")
    return session.to_dict()


@app.post("/api/auth/oauth/{session_id}/code")
def api_oauth_code(session_id: str, payload: OAuthCodePayload) -> dict[str, Any]:
    try:
        session = oauth_manager.submit_code(session_id, payload.code)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return session.to_dict()


@app.post("/api/auth/logout")
def api_auth_logout(payload: OAuthStartPayload) -> dict[str, Any]:
    oauth_manager.logout(payload.provider)
    return {"logged_out": True, "provider": payload.provider}


@app.post("/api/auth/keys")
def api_save_key(payload: SaveKeyPayload) -> dict[str, Any]:
    try:
        save_provider_key(payload.provider, payload.value, ui_language=payload.ui_language)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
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
            detail=f"Formato '{ext}' não suportado. Use: {', '.join(sorted(SUPPORTED_EXTENSIONS))}",
        )

    safe_name = f"{slugify(Path(file.filename).stem)}{ext}"
    dest = UPLOADS_DIR / safe_name
    content = await file.read()
    dest.write_bytes(content)

    return {
        "name": safe_name,
        "path": str(dest),
        "relative_path": dest.relative_to(BOOKS_DIR).as_posix(),
        "size_bytes": len(content),
    }


@app.post("/api/inspect")
def api_inspect(payload: InspectPayload) -> dict[str, Any]:
    target = _resolve_book_path(payload.source_path)
    result = inspect_source(target, mode=payload.extraction_mode)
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
        include_page_evidence=payload.include_page_evidence,
        selected_chapters=payload.selected_chapters,
        model=payload.model,
        api_key=payload.api_key,
        ollama_url=payload.ollama_url,
    )
    job = job_manager.start_job(req)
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


@app.get("/api/skills/{slug}/file")
def api_read_skill_file(slug: str, path: str = Query("SKILL.md")) -> dict[str, Any]:
    try:
        content = get_skill_file(slug, path)
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"slug": slug, "path": path, "content": content}


@app.put("/api/skills/{slug}/file")
def api_save_skill_file(slug: str, payload: SaveFilePayload) -> dict[str, Any]:
    try:
        save_skill_file(slug, payload.path, payload.content)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"saved": True, "slug": slug, "path": payload.path}


@app.delete("/api/skills/{slug}")
def api_delete_skill(slug: str) -> dict[str, Any]:
    try:
        deleted = delete_skill(slug)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="Skill não encontrada.")
    return {"deleted": True, "slug": slug}


@app.post("/api/skills/{slug}/chat")
async def api_skill_chat(slug: str, payload: SkillChatPayload) -> dict[str, Any]:
    try:
        return await job_manager.chat_with_skill(
            slug=slug,
            question=payload.question,
            history=payload.history,
            runner_mode=payload.runner_mode,
            model=payload.model,
            ui_language=payload.ui_language,
        )
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/skills/{slug}/download")
def api_download_skill(slug: str) -> Response:
    try:
        data = build_skill_zip(slug)
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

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
