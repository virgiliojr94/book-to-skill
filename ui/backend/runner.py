"""Orquestrador assíncrono de jobs book-to-skill com streaming SSE e cancelamento."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncIterator

from .auth import check_cli_auth_status, get_effective_key
from .config import BOOK_TO_SKILL_REPO_DIR, SKILLS_DIR
from .extractor import inspect_source, slugify, split_into_chapters
from .i18n import normalize_lang, t

SUPPORTED_CLIS: dict[str, dict[str, Any]] = {
    "cli_claude": {
        "label": "Claude Code CLI",
        "binary": "claude",
        "build_cmd": lambda source, slug, skills_dir: [
            "claude",
            "-p",
            f"/book-to-skill {source} {slug} --output {skills_dir / slug}",
            "--dangerously-skip-permissions",
        ],
    },
    "cli_codex": {
        "label": "OpenAI Codex CLI",
        "binary": "codex",
        "build_cmd": lambda source, slug, skills_dir: [
            "codex",
            "exec",
            f"/book-to-skill {source} {slug}",
        ],
    },
    "cli_gemini": {
        "label": "Google Gemini CLI",
        "binary": "gemini",
        "build_cmd": lambda source, slug, skills_dir: [
            "gemini",
            "-p",
            f"Use a skill /book-to-skill para converter {source} na skill {slug} em {skills_dir / slug}",
            "--yolo",
        ],
    },
    "cli_opencode": {
        "label": "OpenCode CLI",
        "binary": "opencode",
        "build_cmd": lambda source, slug, skills_dir: [
            "opencode",
            "run",
            f"/book-to-skill {source} {slug}",
        ],
    },
    "cli_copilot": {
        "label": "GitHub Copilot CLI",
        "binary": "copilot",
        "build_cmd": lambda source, slug, skills_dir: [
            "copilot",
            "-p",
            f"/book-to-skill {source} {slug}",
        ],
    },
}


@dataclass
class JobRequest:
    source_path: str
    slug: str
    runner_mode: str = "groq"  # cli_claude | cli_codex | cli_opencode | cli_copilot | groq | openai | anthropic | ollama | local_only
    extraction_mode: str = "auto"  # auto | technical
    language: str = "pt-BR"
    ui_language: str = "pt-BR"
    include_page_evidence: bool = True
    selected_chapters: list[int] | None = None
    model: str = ""
    api_key: str = ""
    ollama_url: str = ""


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
            "logs": self.logs[-200:],
        }

    def emit(self, event_type: str, payload: dict[str, Any]) -> None:
        event = {"type": event_type, "data": payload}
        for queue in list(self._subscribers):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                pass

    def log(self, message: str) -> None:
        ts = time.strftime("%H:%M:%S")
        line = f"[{ts}] {message}"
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


class JobManager:
    def __init__(self) -> None:
        self.jobs: dict[str, JobState] = {}

    def detect_environment(self) -> dict[str, Any]:
        home = Path.home()
        auth_probes = {
            "cli_claude": check_cli_auth_status("claude") or bool(get_effective_key("anthropic")),
            "cli_codex": check_cli_auth_status("codex") or bool(get_effective_key("openai")),
            "cli_gemini": check_cli_auth_status("gemini") or bool(get_effective_key("gemini")),
            "cli_opencode": (home / ".local" / "share" / "opencode" / "auth.json").exists(),
            "cli_copilot": (
                (home / ".config" / "gh" / "hosts.yml").exists()
                or (home / ".copilot" / "config.json").exists()
            ),
        }
        login_commands = {
            "cli_claude": "docker exec -it book-to-skill-studio claude auth login",
            "cli_codex": "docker exec -it book-to-skill-studio codex login --device-auth",
            "cli_gemini": "docker exec -it book-to-skill-studio gemini",
            "cli_opencode": "docker exec -it book-to-skill-studio opencode auth login",
            "cli_copilot": "docker exec -it book-to-skill-studio gh auth login",
        }

        clis = {}
        for key, meta in SUPPORTED_CLIS.items():
            binary_path = shutil.which(meta["binary"])
            clis[key] = {
                "label": meta["label"],
                "binary": meta["binary"],
                "available": binary_path is not None,
                "authenticated": bool(auth_probes.get(key, False)),
                "login_command": login_commands.get(key, ""),
                "path": binary_path,
            }

        return {
            "book_to_skill_repo": {
                "path": str(BOOK_TO_SKILL_REPO_DIR),
                "installed": (BOOK_TO_SKILL_REPO_DIR / "SKILL.md").exists(),
                "extractor_available": (
                    (BOOK_TO_SKILL_REPO_DIR / "scripts" / "extract.py").exists()
                    or (BOOK_TO_SKILL_REPO_DIR / "extract.py").exists()
                ),
            },
            "clis": clis,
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
        slug = slugify(req.slug or Path(req.source_path).stem)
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
        if job._process and job._process.returncode is None:
            try:
                job._process.terminate()
                await asyncio.wait_for(job._process.wait(), timeout=3)
            except Exception:
                try:
                    job._process.kill()
                except Exception:
                    pass

        if job._task and not job._task.done():
            job._task.cancel()

        job.status = "cancelled"
        job.stage = "cancelled"
        job.finished_at = datetime.now(timezone.utc).isoformat()
        job.update_stage("cancelled", job.progress, status="cancelled")
        job.emit("done", job.to_dict())
        return True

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

    async def _execute_job(self, job: JobState, req: JobRequest) -> None:
        try:
            job.update_stage("extract", 10, status="running")
            source = Path(req.source_path)
            if not source.exists():
                raise FileNotFoundError(t(job.ui_language, "file_not_found", source=source))

            if req.runner_mode in SUPPORTED_CLIS:
                await self._run_cli_agent(job, req, source)
            else:
                await self._run_api_pipeline(job, req, source)

            job.finished_at = datetime.now(timezone.utc).isoformat()
            job.update_stage("done", 100, status="completed")
            job.log(t(job.ui_language, "skill_ready", slug=job.slug, path=SKILLS_DIR / job.slug))
            job.emit("done", job.to_dict())
        except asyncio.CancelledError:
            job.status = "cancelled"
            job.finished_at = datetime.now(timezone.utc).isoformat()
        except Exception as exc:
            job.error = str(exc)
            job.finished_at = datetime.now(timezone.utc).isoformat()
            job.log(t(job.ui_language, "error_prefix", error=exc))
            job.update_stage("failed", job.progress, status="failed")
            job.emit("done", job.to_dict())

    async def _run_cli_agent(self, job: JobState, req: JobRequest, source: Path) -> None:
        cli_cfg = SUPPORTED_CLIS[req.runner_mode]
        binary = shutil.which(cli_cfg["binary"])
        if not binary:
            raise RuntimeError(t(job.ui_language, "cli_missing", binary=cli_cfg["binary"]))

        SKILLS_DIR.mkdir(parents=True, exist_ok=True)
        cmd = cli_cfg["build_cmd"](source, job.slug, SKILLS_DIR)
        job.log(t(job.ui_language, "cli_running", label=cli_cfg["label"]))
        job.update_stage("distill", 35)

        env = os.environ.copy()
        env["GEMINI_CLI_TRUST_WORKSPACE"] = "true"
        if req.runner_mode == "cli_gemini":
            env["GOOGLE_GENAI_USE_GCA"] = "true"
        if req.api_key:
            env["ANTHROPIC_API_KEY"] = req.api_key
            env["OPENAI_API_KEY"] = req.api_key
            env["GEMINI_API_KEY"] = req.api_key

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            cwd=str(SKILLS_DIR),
            env=env,
        )
        job._process = proc

        assert proc.stdout is not None
        while True:
            raw_line = await proc.stdout.readline()
            if not raw_line:
                break
            decoded = raw_line.decode("utf-8", errors="replace").rstrip()
            if decoded:
                job.log(decoded)

        code = await proc.wait()
        if code != 0:
            joined = "\n".join(job.logs[-20:]).lower()
            if "no longer supported for gemini code assist" in joined or "google_cloud_project" in joined:
                raise RuntimeError(t(job.ui_language, "cli_gemini_deprecated"))
            if any(k in joined for k in ("login", "auth", "unauthorized", "not logged in", "credentials")):
                raise RuntimeError(t(job.ui_language, "cli_auth_expired", label=cli_cfg["label"]))
            raise RuntimeError(t(job.ui_language, "cli_failed", label=cli_cfg["label"], code=code))

        job.update_stage("validate", 90)
        skill_md = SKILLS_DIR / job.slug / "SKILL.md"
        if not skill_md.exists():
            job.log(t(job.ui_language, "skill_md_missing"))

    async def _run_api_pipeline(self, job: JobState, req: JobRequest, source: Path) -> None:
        lang = job.ui_language
        job.log(t(lang, "extracting", name=source.name, mode=req.extraction_mode))
        inspection = await asyncio.to_thread(inspect_source, source, req.extraction_mode)
        job.log(
            t(
                lang,
                "extracted_stats",
                extractor=inspection.extractor_used,
                chars=f"{inspection.total_chars:,}",
                chapters=len(inspection.chapters),
            )
        )

        if inspection.total_chars == 0:
            raise RuntimeError(t(lang, "no_text_extracted"))

        job.update_stage("chapters", 30)
        all_pairs = split_into_chapters(inspection.raw_text)
        selected_set = set(req.selected_chapters) if req.selected_chapters else None
        chosen = [
            pair for pair in all_pairs
            if selected_set is None or pair[0].index in selected_set
        ]
        if not chosen:
            chosen = all_pairs

        skill_dir = SKILLS_DIR / job.slug
        chapters_dir = skill_dir / "chapters"
        chapters_dir.mkdir(parents=True, exist_ok=True)

        evidence_records: list[dict[str, Any]] = []
        chapter_index_lines: list[str] = []

        for idx, (preview, body) in enumerate(chosen, start=1):
            ch_slug = slugify(preview.title)[:40]
            filename = f"ch{idx:02d}-{ch_slug}.md"
            header = f"# {preview.title}\n\n"
            if req.include_page_evidence and preview.start_page is not None:
                header += f"> Origem física aproximada: página {preview.start_page}\n\n"
            (chapters_dir / filename).write_text(header + body.strip() + "\n", encoding="utf-8")

            chapter_index_lines.append(
                f"- `chapters/{filename}` — **{preview.title}** ({preview.char_count:,} chars"
                + (f", p. {preview.start_page}" if preview.start_page else "")
                + ")"
            )
            evidence_records.append(
                {
                    "chapter": idx,
                    "file": f"chapters/{filename}",
                    "title": preview.title,
                    "start_page": preview.start_page,
                    "char_count": preview.char_count,
                }
            )

        if req.include_page_evidence:
            (skill_dir / "evidence.json").write_text(
                json.dumps(
                    {
                        "source": source.name,
                        "extractor": inspection.extractor_used,
                        "chapters": evidence_records,
                    },
                    indent=2,
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            job.log(t(lang, "evidence_saved"))

        job.log(t(lang, "chapters_saved", count=len(chosen)))
        job.update_stage("distill", 55)

        max_ctx_chars = 12000 if req.runner_mode == "groq" else 28000
        sample_context = self._build_distillation_context(chosen, max_chars=max_ctx_chars)

        if req.runner_mode == "local_only":
            job.log(t(lang, "offline_mode"))
            skill_md, cheatsheet_md, glossary_md = self._build_offline_templates(
                job.slug, source.name, chapter_index_lines
            )
        else:
            job.log(t(lang, "distilling", provider=req.runner_mode))
            chapter_index_str = "\n".join(chapter_index_lines)
            prompt = self._build_book_to_skill_prompt(
                slug=job.slug,
                source_name=source.name,
                language=req.language,
                chapter_index=chapter_index_str,
                excerpt=sample_context,
            )
            try:
                raw_response = await self._call_llm(req, prompt)
            except RuntimeError as exc:
                err_low = str(exc).lower()
                if "request too large" in err_low or "413" in err_low or "tokens per minute" in err_low:
                    smaller_context = self._build_distillation_context(chosen, max_chars=max(5000, max_ctx_chars // 2))
                    retry_prompt = self._build_book_to_skill_prompt(
                        slug=job.slug,
                        source_name=source.name,
                        language=req.language,
                        chapter_index=chapter_index_str,
                        excerpt=smaller_context,
                    )
                    raw_response = await self._call_llm(req, retry_prompt)
                else:
                    raise
            skill_md, cheatsheet_md, glossary_md = self._parse_distillation_blocks(
                raw_response, job.slug, source.name, chapter_index_lines
            )

        job.update_stage("validate", 88)
        (skill_dir / "SKILL.md").write_text(skill_md, encoding="utf-8")
        (skill_dir / "cheatsheet.md").write_text(cheatsheet_md, encoding="utf-8")
        (skill_dir / "glossary.md").write_text(glossary_md, encoding="utf-8")
        job.log(t(lang, "files_validated"))

    @staticmethod
    def _build_distillation_context(
        chosen: list[tuple[Any, str]], max_chars: int = 24000
    ) -> str:
        per_chapter = max(350, max_chars // max(1, len(chosen)))
        chunks = []
        for preview, body in chosen:
            chunks.append(f"## {preview.title}\n{body[:per_chapter]}")
        return "\n\n---\n\n".join(chunks)[:max_chars]

    @staticmethod
    def _build_book_to_skill_prompt(
        slug: str,
        source_name: str,
        language: str,
        chapter_index: str,
        excerpt: str,
    ) -> str:
        return f"""Você é o compilador oficial do padrão Agent Skills (virgiliojr94/book-to-skill).
Idioma de saída: {language}.
Obra fonte: {source_name}
Slug da skill: {slug}

Gere EXATAMENTE os 3 blocos abaixo separados pelos delimitadores literais:

===SKILL.MD===
---
name: {slug}
description: Resumo conciso de 1-2 frases dizendo quando e por que o agente deve carregar esta skill.
---

# {source_name}

## Quando Usar Esta Skill
- Cenários concretos de aplicação

## Modelos Mentais e Frameworks Nomeados
- Extraia os frameworks centrais e regras operacionais da obra

## Regras de Decisão (Se X -> Faça Y)
- Regras acionáveis e verificáveis

## Anti-Padrões (O Que Evitar)
- Erros comuns apontados na obra

## Roteamento Sob Demanda (Capítulos)
Inclua exatamente a tabela/lista de capítulos abaixo indicando quando abrir cada arquivo:
{chapter_index}

===CHEATSHEET.MD===
# Cheatsheet — {source_name}
- Checklist rápido, comandos, fórmulas ou heurísticas para consulta imediata

===GLOSSARY.MD===
# Glossário — {source_name}
- Termos técnicos e conceitos-chave definidos com fidelidade ao autor

---
TRECHOS EXTRAÍDOS DA OBRA:
{excerpt}
"""

    @staticmethod
    def _parse_distillation_blocks(
        raw: str, slug: str, source_name: str, chapter_index_lines: list[str]
    ) -> tuple[str, str, str]:
        p1 = raw.find("===SKILL.MD===")
        p2 = raw.find("===CHEATSHEET.MD===")
        p3 = raw.find("===GLOSSARY.MD===")

        if p1 != -1 and p2 != -1 and p3 != -1 and p1 < p2 < p3:
            skill_md = raw[p1 + len("===SKILL.MD===") : p2].strip()
            cheatsheet = raw[p2 + len("===CHEATSHEET.MD===") : p3].strip()
            glossary = raw[p3 + len("===GLOSSARY.MD===") :].strip()
            return skill_md + "\n", cheatsheet + "\n", glossary + "\n"

        # Fallback seguro se o modelo não seguiu os delimitadores
        chapters_block = "\n".join(chapter_index_lines)
        skill_md = (
            f"---\nname: {slug}\ndescription: Skill gerada a partir de {source_name}.\n---\n\n"
            f"{raw.strip()}\n\n## Roteamento Sob Demanda (Capítulos)\n{chapters_block}\n"
        )
        return (
            skill_md,
            f"# Cheatsheet — {source_name}\n\nConsulte `SKILL.md` e `chapters/`.\n",
            f"# Glossário — {source_name}\n\nConsulte `SKILL.md` e `chapters/`.\n",
        )

    @staticmethod
    def _build_offline_templates(
        slug: str, source_name: str, chapter_index_lines: list[str]
    ) -> tuple[str, str, str]:
        chapters_block = "\n".join(chapter_index_lines)
        skill_md = f"""---
name: {slug}
description: Conhecimento estruturado sob demanda extraído de {source_name}.
---

# {source_name}

> Gerado em modo offline (extração estrutural). Você pode enriquecer esta seção com um provedor de IA ou editar manualmente.

## Roteamento Sob Demanda (Capítulos)
{chapters_block}
"""
        cheatsheet = f"# Cheatsheet — {source_name}\n\n- Adicione aqui regras práticas e checklists rápidos.\n"
        glossary = f"# Glossário — {source_name}\n\n- Adicione aqui os termos-chave da obra.\n"
        return skill_md, cheatsheet, glossary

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
        except Exception:
            pass

        if resp.status_code in (401, 403):
            raise RuntimeError(t(lang, "api_401", provider=provider))
        if resp.status_code == 429:
            raise RuntimeError(t(lang, "api_429", provider=provider))
        if resp.status_code == 404:
            raise RuntimeError(t(lang, "api_404", provider=provider, detail=detail))
        if resp.status_code >= 500:
            raise RuntimeError(t(lang, "api_5xx", provider=provider, code=resp.status_code))
        raise RuntimeError(t(lang, "api_other", provider=provider, detail=detail))

    async def _call_llm(self, req: JobRequest, prompt: str) -> str:
        import httpx

        mode = req.runner_mode
        lang = normalize_lang(req.ui_language)
        try:
            async with httpx.AsyncClient(timeout=180.0) as client:
                if mode == "groq":
                    api_key = self._clean_api_key(req.api_key, "groq", "Groq", lang)
                    preferred = req.model.strip() or os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")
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
                    model = req.model.strip() or os.getenv("OPENAI_MODEL", "gpt-4o-mini")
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
                    model = req.model.strip() or os.getenv("ANTHROPIC_MODEL", "claude-3-5-sonnet-latest")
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
                    preferred = req.model.strip() or os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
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
                    base_url = (
                        get_effective_key("ollama_url", req.ollama_url)
                        or "http://host.docker.internal:11434"
                    ).rstrip("/")
                    model = req.model.strip() or os.getenv("OLLAMA_MODEL", "llama3.1")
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

        req = JobRequest(
            source_path="",
            slug=slug,
            runner_mode=mode,
            model=model,
            ui_language=lang,
        )
        answer = await self._call_llm(req, prompt)
        return {"answer": answer.strip(), "sources": sources, "provider": mode}


job_manager = JobManager()
