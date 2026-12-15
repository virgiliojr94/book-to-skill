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

from .auth import check_cli_auth_status, get_effective_key, load_saved_keys
from .config import BOOK_TO_SKILL_REPO_DIR, SKILLS_DIR
from .extractor import inspect_source, slugify, split_into_chapters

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
        )
        self.jobs[job_id] = job
        job._task = asyncio.create_task(self._execute_job(job, req))
        return job

    async def cancel_job(self, job_id: str) -> bool:
        job = self.jobs.get(job_id)
        if not job or job.status not in {"queued", "running"}:
            return False

        job.log("⚠️ Cancelamento solicitado pelo usuário...")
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
                raise FileNotFoundError(f"Arquivo ou pasta não encontrado: {source}")

            if req.runner_mode in SUPPORTED_CLIS:
                await self._run_cli_agent(job, req, source)
            else:
                await self._run_api_pipeline(job, req, source)

            job.finished_at = datetime.now(timezone.utc).isoformat()
            job.update_stage("done", 100, status="completed")
            job.log(f"✅ Skill '{job.slug}' pronta em {SKILLS_DIR / job.slug}")
            job.emit("done", job.to_dict())
        except asyncio.CancelledError:
            job.status = "cancelled"
            job.finished_at = datetime.now(timezone.utc).isoformat()
        except Exception as exc:
            job.error = str(exc)
            job.finished_at = datetime.now(timezone.utc).isoformat()
            job.log(f"❌ Erro: {exc}")
            job.update_stage("failed", job.progress, status="failed")
            job.emit("done", job.to_dict())

    async def _run_cli_agent(self, job: JobState, req: JobRequest, source: Path) -> None:
        cli_cfg = SUPPORTED_CLIS[req.runner_mode]
        binary = shutil.which(cli_cfg["binary"])
        if not binary:
            raise RuntimeError(
                f"CLI '{cli_cfg['binary']}' não está instalado no container. "
                "Escolha um provedor de API direta (Groq/OpenAI/Anthropic/Ollama) ou instale o CLI na imagem Docker."
            )

        SKILLS_DIR.mkdir(parents=True, exist_ok=True)
        cmd = cli_cfg["build_cmd"](source, job.slug, SKILLS_DIR)
        job.log(f"🚀 Executando {cli_cfg['label']}: {' '.join(cmd)}")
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
                raise RuntimeError(
                    "O login OAuth pessoal do Gemini CLI foi descontinuado pelo Google para contas individuais. "
                    "Use 'Google Gemini (Chave de API)' com uma chave gratuita de aistudio.google.com/apikey em 'Conectar Conta'."
                )
            if any(k in joined for k in ("login", "auth", "unauthorized", "not logged in", "credentials")):
                raise RuntimeError(
                    f"Sua conta do {cli_cfg['label']} não está autenticada ou expirou. "
                    "Clique em 'Conectar Conta' no topo para entrar novamente."
                )
            raise RuntimeError(
                f"O {cli_cfg['label']} encontrou um erro ao gerar a skill (código {code}). "
                "Verifique os detalhes acima ou tente outro provedor em 'Qual IA usar?'."
            )

        job.update_stage("validate", 90)
        skill_md = SKILLS_DIR / job.slug / "SKILL.md"
        if not skill_md.exists():
            job.log("⚠️ SKILL.md não encontrado no destino padrão; verifique os logs acima.")

    async def _run_api_pipeline(self, job: JobState, req: JobRequest, source: Path) -> None:
        job.log(f"📖 Extraindo texto de '{source.name}' (modo: {req.extraction_mode})...")
        inspection = await asyncio.to_thread(inspect_source, source, req.extraction_mode)
        job.log(
            f"🔎 Extrator usado: {inspection.extractor_used} | "
            f"{inspection.total_chars:,} caracteres | {len(inspection.chapters)} capítulos detectados."
        )

        if inspection.total_chars == 0:
            raise RuntimeError(
                "Não foi possível extrair texto deste arquivo. Verifique se o PDF não é apenas imagem escaneada."
            )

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
            job.log("📌 Sidecar de evidências físicas salvo em evidence.json.")

        job.log(f"📂 {len(chosen)} arquivos modulares gravados em chapters/.")
        job.update_stage("distill", 55)

        sample_context = self._build_distillation_context(chosen, max_chars=24000)

        if req.runner_mode == "local_only":
            job.log("⚡ Modo offline (sem LLM): gerando estrutura base Book-to-Skill.")
            skill_md, cheatsheet_md, glossary_md = self._build_offline_templates(
                job.slug, source.name, chapter_index_lines
            )
        else:
            job.log(f"🧠 Destilando frameworks, regras de decisão e anti-padrões via {req.runner_mode}...")
            prompt = self._build_book_to_skill_prompt(
                slug=job.slug,
                source_name=source.name,
                language=req.language,
                chapter_index="\n".join(chapter_index_lines),
                excerpt=sample_context,
            )
            raw_response = await self._call_llm(req, prompt)
            skill_md, cheatsheet_md, glossary_md = self._parse_distillation_blocks(
                raw_response, job.slug, source.name, chapter_index_lines
            )

        job.update_stage("validate", 88)
        (skill_dir / "SKILL.md").write_text(skill_md, encoding="utf-8")
        (skill_dir / "cheatsheet.md").write_text(cheatsheet_md, encoding="utf-8")
        (skill_dir / "glossary.md").write_text(glossary_md, encoding="utf-8")
        job.log("📝 SKILL.md, cheatsheet.md e glossary.md validados e salvos.")

    @staticmethod
    def _build_distillation_context(
        chosen: list[tuple[Any, str]], max_chars: int = 24000
    ) -> str:
        per_chapter = max(1200, max_chars // max(1, len(chosen)))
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
    def _clean_api_key(raw_key: str, provider_id: str, provider_label: str) -> str:
        key = get_effective_key(provider_id, raw_key)
        if not key:
            raise RuntimeError(
                f"Chave de API não configurada para {provider_label}. Clique em 'Contas' no topo para conectar."
            )
        if not key.isascii():
            raise RuntimeError(
                f"A chave informada para {provider_label} contém caracteres inválidos (ex.: acentos ou emojis). "
                "Cole apenas a chave pura."
            )
        return key

    @staticmethod
    def _raise_api_error(provider: str, resp: Any) -> None:
        if resp is None:
            raise RuntimeError(f"Não foi possível obter resposta de {provider}. Verifique sua conexão.")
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
            raise RuntimeError(
                f"Chave de API inválida ou sem permissão em {provider}. "
                "Abra 'Conectar Conta' e confira sua chave."
            )
        if resp.status_code == 429:
            raise RuntimeError(
                f"Limite de uso atingido em {provider}. Aguarde alguns instantes ou escolha outra IA."
            )
        if resp.status_code == 404:
            raise RuntimeError(
                f"Modelo não encontrado em {provider}. Deixe o campo 'Modelo específico' vazio para usar o padrão. ({detail})"
            )
        if resp.status_code >= 500:
            raise RuntimeError(
                f"O serviço de {provider} está temporariamente indisponível ({resp.status_code}). Tente novamente em instantes."
            )
        raise RuntimeError(f"Erro em {provider}: {detail}")

    async def _call_llm(self, req: JobRequest, prompt: str) -> str:
        import httpx

        mode = req.runner_mode
        try:
            async with httpx.AsyncClient(timeout=180.0) as client:
                if mode == "groq":
                    api_key = self._clean_api_key(req.api_key, "groq", "Groq")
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
                    self._raise_api_error("Groq", last_resp)

                if mode == "openai":
                    api_key = self._clean_api_key(req.api_key, "openai", "OpenAI")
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
                    self._raise_api_error("OpenAI", resp)
                    return resp.json()["choices"][0]["message"]["content"]

                if mode == "anthropic":
                    api_key = self._clean_api_key(req.api_key, "anthropic", "Anthropic")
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
                    self._raise_api_error("Anthropic", resp)
                    content = resp.json().get("content", [])
                    return "".join(block.get("text", "") for block in content)

                if mode == "gemini":
                    api_key = self._clean_api_key(req.api_key, "gemini", "Google Gemini")
                    preferred = req.model.strip() or os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
                    candidates = [preferred]
                    if not req.model.strip():
                        for fallback in ("gemini-2.0-flash", "gemini-1.5-flash"):
                            if fallback not in candidates:
                                candidates.append(fallback)

                    last_resp = None
                    for model in candidates:
                        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
                        resp = await client.post(
                            url,
                            params={"key": api_key},
                            json={
                                "contents": [{"parts": [{"text": prompt}]}],
                                "generationConfig": {"temperature": 0.2},
                            },
                        )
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
                    self._raise_api_error("Google Gemini", last_resp)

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
                    self._raise_api_error("Ollama", resp)
                    return resp.json().get("response", "")
        except httpx.ConnectError as exc:
            if mode == "ollama":
                raise RuntimeError(
                    "Não foi possível conectar ao Ollama. Verifique se o Ollama está aberto no seu computador."
                ) from exc
            raise RuntimeError(
                "Sem conexão com o servidor de IA. Verifique sua internet e tente novamente."
            ) from exc
        except httpx.TimeoutException as exc:
            raise RuntimeError(
                "A IA demorou mais do que o esperado para responder. Tente novamente ou selecione menos capítulos."
            ) from exc

        raise RuntimeError(f"Modo de execução não suportado: {mode}")


job_manager = JobManager()
