"""Orquestrador assíncrono de jobs book-to-skill com streaming SSE e cancelamento.

A job runs the official flow, end to end:

1. extract   - ``scripts/extract.py`` (core_bridge.run_extraction)
2. compile   - the user's agent follows ``SKILL.md`` / ``GENERATION.md`` (adapters)
3. validate  - format validation, injection scan, fidelity gate, provenance
4. library   - only a skill that passed every gate is moved into SKILLS_DIR

Everything happens inside a per-job folder in the Studio state directory. The
extracted book text never reaches the skills library, and the work folder is
removed when the job ends. A skill that fails a gate stays in the job folder
(``out/``) so the user can see why; it is not added to the library.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import re
import logging
import os
import shutil
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncIterator

from .adapters import ADAPTERS, CompileContext, get_adapter, use_api_keys_for_agents
from .auth import check_cli_auth_status, get_effective_key
from .config import (
    AGENT_TIMEOUT_SECONDS,
    JOBS_DIR,
    SKILLS_DIR,
    STATE_DIR,
)
from .core_bridge import (
    CoreError,
    QualityReport,
    core_available,
    python_bin,
    run_compile_gates,
    run_extraction,
    save_report,
)
from .extractor import slugify
from .i18n import normalize_lang, t

logger = logging.getLogger("book_to_skill_studio.runner")

_LOG_LINE_LIMIT = 2000


class UnsupportedRunner(ValueError):
    """The runner mode names no agent adapter."""


@dataclass
class JobRequest:
    source_path: str
    slug: str
    runner_mode: str = "cli_claude"  # an adapter id from adapters.ADAPTERS
    extraction_mode: str = "auto"  # auto | technical
    language: str = "pt-BR"
    ui_language: str = "pt-BR"
    selected_chapters: list[int] | None = None
    purpose: str = ""
    depth: str = "reference"  # reference | study
    model: str = ""  # empty = the agent CLI's default model


@dataclass
class JobState:
    id: str
    slug: str
    source_path: str
    runner_mode: str
    ui_language: str = "pt-BR"
    status: str = "queued"  # queued | running | completed | failed | cancelled
    stage: str = "queued"
    progress: int = 0
    created_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    finished_at: str | None = None
    error: str | None = None
    quality: dict[str, Any] | None = None
    logs: list[str] = field(default_factory=list)
    _subscribers: list[asyncio.Queue[dict[str, Any]]] = field(
        default_factory=list, repr=False
    )
    _task: asyncio.Task[None] | None = field(default=None, repr=False)
    _process: asyncio.subprocess.Process | None = field(default=None, repr=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "slug": self.slug,
            "source_path": self.source_path,
            "runner_mode": self.runner_mode,
            "status": self.status,
            "stage": self.stage,
            "progress": self.progress,
            "created_at": self.created_at,
            "finished_at": self.finished_at,
            "error": self.error,
            "quality": self.quality,
            "logs": self.logs[-200:],
        }

    def emit(self, event_type: str, payload: dict[str, Any]) -> None:
        event = {"type": event_type, "data": payload}
        for queue in list(self._subscribers):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                # A slow browser tab misses some live lines; the snapshot still has them.
                logger.debug("Dropping event for a full subscriber queue")

    def log(self, message: str) -> None:
        ts = time.strftime("%H:%M:%S")
        line = f"[{ts}] {message}"[:_LOG_LINE_LIMIT]
        self.logs.append(line)
        self.emit("log", {"line": line})

    def update_stage(self, stage: str, progress: int, status: str | None = None) -> None:
        self.stage = stage
        self.progress = progress
        if status:
            self.status = status
        self.emit(
            "status",
            {
                "status": self.status,
                "stage": self.stage,
                "progress": self.progress,
                "error": self.error,
                "slug": self.slug,
            },
        )


class JobFailed(RuntimeError):
    """Expected failure with a message that is safe to show in the UI."""


class JobManager:
    def __init__(self) -> None:
        self.jobs: dict[str, JobState] = {}

    def detect_environment(self) -> dict[str, Any]:
        # Agents run on their own login. A saved API key counts only when the
        # user opted in with B2S_AGENT_USE_API_KEY=1.
        keys = use_api_keys_for_agents()
        auth_probes = {
            "cli_claude": check_cli_auth_status("claude") or (keys and bool(get_effective_key("anthropic"))),
            "cli_codex": check_cli_auth_status("codex") or (keys and bool(get_effective_key("openai"))),
            "cli_gemini": check_cli_auth_status("gemini") or (keys and bool(get_effective_key("gemini"))),
        }
        clis = {}
        for key, adapter in ADAPTERS.items():
            binary_path = adapter.available()
            clis[key] = {
                "label": adapter.label,
                "binary": adapter.binary,
                "available": binary_path is not None,
                "authenticated": bool(auth_probes.get(key, False)),
                "login_command": adapter.login_command,
                "billing": "api_key" if keys else "login",
            }
        core = core_available()
        return {
            "book_to_skill_repo": {
                "installed": core["skill_md"] and core["generation_md"],
                "extractor_available": core["extractor"],
                "gates_available": core["gates"],
            },
            "clis": clis,
            # Keys below are used only by Skill Chat (providers.py).
            "api_keys_configured": {
                "groq": bool(get_effective_key("groq")),
                "openai": bool(get_effective_key("openai")),
                "anthropic": bool(get_effective_key("anthropic")),
                "gemini": bool(get_effective_key("gemini")),
                "ollama": bool(get_effective_key("ollama_url")),
            },
            "saved_ollama_url": get_effective_key("ollama_url") or "http://host.docker.internal:11434",
        }

    def list_jobs(self) -> list[dict[str, Any]]:
        return [
            j.to_dict()
            for j in sorted(self.jobs.values(), key=lambda x: x.created_at, reverse=True)
        ]

    def get_job(self, job_id: str) -> JobState | None:
        return self.jobs.get(job_id)

    def start_job(self, req: JobRequest) -> JobState:
        adapter = get_adapter(req.runner_mode)
        if not adapter:
            raise UnsupportedRunner("unsupported_runner")
        req.model = adapter.validate_model(req.model)  # raises InvalidModel
        # Empty name: the agent names the skill from title and author (Step 5).
        slug = slugify(req.slug) if req.slug.strip() else ""
        job_id = uuid.uuid4().hex[:12]
        job = JobState(
            id=job_id,
            slug=slug,
            source_path=req.source_path,
            runner_mode=req.runner_mode,
            ui_language=normalize_lang(req.ui_language),
        )
        self.jobs[job_id] = job
        job._task = asyncio.create_task(self._execute_job(job, req))
        return job

    async def cancel_job(self, job_id: str) -> bool:
        job = self.jobs.get(job_id)
        if not job or job.status not in {"queued", "running"}:
            return False

        job.log(t(job.ui_language, "cancel_requested"))
        await self._stop_process(job)

        if job._task and not job._task.done():
            job._task.cancel()

        job.status = "cancelled"
        job.stage = "cancelled"
        job.finished_at = datetime.now(timezone.utc).isoformat()
        job.update_stage("cancelled", job.progress, status="cancelled")
        job.emit("done", job.to_dict())
        return True

    @staticmethod
    async def _stop_process(job: JobState) -> None:
        proc = job._process
        if not proc or proc.returncode is not None:
            return
        try:
            proc.terminate()
            await asyncio.wait_for(proc.wait(), timeout=3)
        except (ProcessLookupError, asyncio.TimeoutError):
            try:
                proc.kill()
            except ProcessLookupError:
                logger.debug("Agent process already exited")

    async def subscribe(self, job_id: str) -> AsyncIterator[str]:
        job = self.jobs.get(job_id)
        if not job:
            yield f"data: {json.dumps({'type': 'error', 'data': {'error': 'Job não encontrado'}})}\n\n"
            return

        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=256)
        job._subscribers.append(queue)

        # Snapshot inicial
        yield f"data: {json.dumps({'type': 'snapshot', 'data': job.to_dict()})}\n\n"

        if job.status in {"completed", "failed", "cancelled"}:
            job._subscribers.remove(queue)
            return

        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15)
                    yield f"data: {json.dumps(event)}\n\n"
                    if event["type"] == "done":
                        break
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
        finally:
            if queue in job._subscribers:
                job._subscribers.remove(queue)

    # ------------------------------------------------------------------
    # Pipeline
    # ------------------------------------------------------------------

    async def _execute_job(self, job: JobState, req: JobRequest) -> None:
        lang = job.ui_language
        job_dir = JOBS_DIR / job.id
        try:
            job.update_stage("extract", 10, status="running")
            source = Path(req.source_path)
            if not source.exists():
                raise JobFailed(t(lang, "file_not_found", source=source.name))

            extraction = await self._extract(job, req, source, job_dir)
            all_chapters = extraction.chapters()
            chapters = self._selected_chapters(all_chapters, req.selected_chapters)

            job.update_stage("distill", 30)
            ctx = CompileContext(
                job_dir=job_dir,
                skills_home=job_dir / "out",
                skill_dir=(job_dir / "out" / job.slug) if job.slug else (job_dir / "out"),
                workdir=extraction.workdir,
                slug=job.slug,
                sources=[str(source)],
                book_type="technical" if req.extraction_mode == "technical" else "text",
                language=req.language,
                depth="study" if req.depth == "study" else "reference",
                purpose=req.purpose[:500],
                chapters=chapters if (req.selected_chapters and all_chapters) else [],
                python=python_bin(),
                model=req.model,
                has_chapter_ranges=bool(all_chapters),
            )
            ctx.skills_home.mkdir(parents=True, exist_ok=True)
            await self._run_agent(job, req, ctx)

            job.update_stage("validate", 85)
            if not job.slug:
                ctx = self._adopt_agent_name(job, ctx)
            if not (ctx.skill_dir / "SKILL.md").is_file():
                raise JobFailed(t(lang, "skill_md_missing"))
            report = await self._validate(job, ctx, extraction)
            if not report.passed:
                raise JobFailed(t(lang, "gates_failed"))

            job.update_stage("library", 95)
            self._publish_to_library(ctx.skill_dir, job.slug)
            save_report(report)

            job.finished_at = datetime.now(timezone.utc).isoformat()
            job.update_stage("done", 100, status="completed")
            job.log(t(lang, "skill_ready", slug=job.slug, path=SKILLS_DIR / job.slug))
            job.emit("done", job.to_dict())
        except asyncio.CancelledError:
            await self._stop_process(job)
            job.status = "cancelled"
            job.finished_at = datetime.now(timezone.utc).isoformat()
        except (JobFailed, CoreError) as exc:
            message = t(lang, exc.public) if isinstance(exc, CoreError) else str(exc)
            if isinstance(exc, CoreError) and exc.detail:
                job.log(exc.detail)
            self._fail(job, message)
        except Exception:
            logger.exception("Job %s failed unexpectedly", job.id)
            self._fail(job, t(lang, "unexpected_error"))
        finally:
            # The work folder holds the extracted book text: never keep it. A
            # skill that failed a gate stays in out/ so the user can inspect it.
            shutil.rmtree(job_dir / "work", ignore_errors=True)
            if job.status == "completed":
                shutil.rmtree(job_dir, ignore_errors=True)

    @staticmethod
    def _fail(job: JobState, message: str) -> None:
        job.error = message
        job.finished_at = datetime.now(timezone.utc).isoformat()
        job.log(t(job.ui_language, "error_prefix", error=message))
        job.update_stage("failed", job.progress, status="failed")
        job.emit("done", job.to_dict())

    async def _extract(self, job: JobState, req: JobRequest, source: Path, job_dir: Path):
        lang = job.ui_language
        job.log(t(lang, "extracting", name=source.name, mode=req.extraction_mode))
        extraction = await asyncio.to_thread(
            run_extraction, [source], req.extraction_mode, job_dir / "work"
        )
        meta = extraction.metadata
        job.log(
            t(
                lang,
                "extracted_stats",
                extractor=meta.get("extraction_method") or "book-to-skill",
                chars=f"{int(meta.get('chars') or 0):,}",
                chapters=len(meta.get("chapter_ranges") or []),
            )
        )
        if not int(meta.get("chars") or 0):
            raise JobFailed(t(lang, "no_text_extracted"))
        if not meta.get("chapter_ranges"):
            # Documented fallback (GENERATION.md Step 7): without chapter_ranges the
            # agent locates chapters by their headings. Say so instead of hiding it.
            job.log(
                t(
                    lang,
                    "no_chapter_ranges",
                    detected=int(meta.get("chapters_detected") or 0),
                    method=meta.get("chapters_method") or "none",
                )
            )
        return extraction

    @staticmethod
    def _selected_chapters(chapters: list[dict[str, Any]], selected: list[int] | None) -> list[dict[str, Any]]:
        if not selected:
            return chapters
        wanted = set(selected)
        chosen = [c for c in chapters if c["index"] in wanted]
        return chosen or chapters

    async def _run_agent(self, job: JobState, req: JobRequest, ctx: CompileContext) -> None:
        lang = job.ui_language
        adapter = get_adapter(req.runner_mode)
        if adapter is None:
            raise JobFailed(t(lang, "unsupported_mode", mode=req.runner_mode))
        if not adapter.available():
            raise JobFailed(t(lang, "cli_missing", binary=adapter.binary))

        cmd = adapter.command(ctx)
        job.log(t(lang, "cli_running", label=adapter.label))
        job.log(t(lang, "agent_model", model=ctx.model or t(lang, "model_default")))

        env = adapter.environment(os.environ.copy(), get_effective_key(adapter.key_provider))
        env["BOOK_SKILL_WORKDIR"] = str(ctx.workdir)
        env["PYTHON_BIN"] = ctx.python
        env["PYTHONDONTWRITEBYTECODE"] = "1"

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            cwd=str(ctx.job_dir),
            env=env,
        )
        job._process = proc

        async def _pump() -> None:
            assert proc.stdout is not None
            while True:
                raw_line = await proc.stdout.readline()
                if not raw_line:
                    break
                decoded = raw_line.decode("utf-8", errors="replace").rstrip()
                if decoded:
                    job.log(decoded)

        try:
            await asyncio.wait_for(_pump(), timeout=AGENT_TIMEOUT_SECONDS)
        except asyncio.TimeoutError as exc:
            await self._stop_process(job)
            raise JobFailed(t(lang, "agent_timeout", label=adapter.label)) from exc
        code = await proc.wait()
        job._process = None

        if code != 0:
            joined = "\n".join(job.logs[-20:]).lower()
            if "no longer supported for gemini code assist" in joined or "google_cloud_project" in joined:
                raise JobFailed(t(lang, "cli_gemini_deprecated"))
            if any(k in joined for k in ("login", "auth", "unauthorized", "not logged in", "credentials")):
                raise JobFailed(t(lang, "cli_auth_expired", label=adapter.label))
            raise JobFailed(t(lang, "cli_failed", label=adapter.label, code=code))

    @staticmethod
    def _adopt_agent_name(job: JobState, ctx: CompileContext) -> CompileContext:
        """The agent chose the name: take the one folder it created with a SKILL.md."""
        folders = [d for d in ctx.skills_home.iterdir() if d.is_dir() and (d / "SKILL.md").is_file()]
        if len(folders) != 1:
            raise JobFailed(t(job.ui_language, "skill_md_missing"))
        name = folders[0].name
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", name):
            raise JobFailed(t(job.ui_language, "agent_bad_name", name=name[:80]))
        job.slug = name
        job.log(t(job.ui_language, "agent_named_skill", slug=name))
        job.update_stage(job.stage, job.progress)
        return dataclasses.replace(ctx, slug=name, skill_dir=folders[0])

    async def _validate(self, job: JobState, ctx: CompileContext, extraction) -> QualityReport:
        lang = job.ui_language
        job.log(t(lang, "gates_running"))
        forbidden = [str(ctx.job_dir), str(ctx.job_dir.resolve()), str(JOBS_DIR.resolve())]
        gates = await asyncio.to_thread(run_compile_gates, ctx.skill_dir, extraction, forbidden)
        report = QualityReport(slug=job.slug, kind="compile", gates=gates)
        for gate in gates:
            if gate.skipped:
                job.log(t(lang, "gate_skipped", name=gate.name))
            elif gate.passed:
                job.log(t(lang, "gate_passed", name=gate.name))
            else:
                job.log(t(lang, "gate_failed", name=gate.name, reason=gate.reason or f"exit {gate.exit_code}"))
                if gate.output:
                    job.log(gate.output)
        job.quality = report.to_dict()
        return report

    @staticmethod
    def _publish_to_library(skill_dir: Path, slug: str) -> None:
        """Move a skill that passed every gate into the library. An existing
        skill with the same name is kept in the Studio state folder, not deleted."""
        SKILLS_DIR.mkdir(parents=True, exist_ok=True)
        target = SKILLS_DIR / slug
        if target.exists():
            backup = STATE_DIR / "replaced" / f"{slug}-{time.strftime('%Y%m%d-%H%M%S')}"
            backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(target), str(backup))
        shutil.move(str(skill_dir), str(target))


job_manager = JobManager()
