"""Integration layer between the Studio and the book-to-skill core.

The Studio never extracts, generates or validates on its own. Everything goes
through the core's documented entry points:

* ``scripts/extract.py``                  - deterministic extraction (SKILL.md Step 2)
* ``tools/validate_skill.py``             - SKILL.md format validation
* ``tools/scan_generated_skill.py``       - injection / unsafe-authority scan (Step 9.5)
* ``tools/ground_check.py``               - fidelity gate against the source text (Step 9.5b)
* ``tools/write_skill_provenance.py``     - provenance manifest (Step 10)

Each tool runs as a subprocess with an argument list (never a shell), and its
exit code decides the result. Output is kept short so it can be shown in the UI.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import (
    BOOK_TO_SKILL_REPO_DIR,
    EXTRACT_TIMEOUT_SECONDS,
    QUALITY_DIR,
)

logger = logging.getLogger("book_to_skill_studio.core")

GATE_TIMEOUT_SECONDS = 300
_OUTPUT_LIMIT = 4000
_PATH_LINE_RE = re.compile(r"^\s*(Workdir|Text|Meta)\s*->\s*(.+?)\s*$", re.MULTILINE)


class CoreError(RuntimeError):
    """A core entry point failed. ``public`` is safe to show in the browser."""

    def __init__(self, public: str, detail: str = "") -> None:
        super().__init__(public)
        self.public = public
        self.detail = detail


def python_bin() -> str:
    """Interpreter used for core scripts (the one running the Studio)."""
    return sys.executable or "python3"


def core_path(*parts: str) -> Path:
    return BOOK_TO_SKILL_REPO_DIR.joinpath(*parts)


def extractor_script() -> Path:
    return core_path("scripts", "extract.py")


def core_available() -> dict[str, bool]:
    return {
        "skill_md": core_path("SKILL.md").is_file(),
        "generation_md": core_path("GENERATION.md").is_file(),
        "extractor": extractor_script().is_file(),
        "gates": all(
            core_path("tools", name).is_file()
            for name in (
                "validate_skill.py",
                "scan_generated_skill.py",
                "ground_check.py",
                "write_skill_provenance.py",
            )
        ),
    }


def _tail(text: str, limit: int = _OUTPUT_LIMIT) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else "…" + text[-limit:]


# --------------------------------------------------------------------------
# Extraction
# --------------------------------------------------------------------------


@dataclass
class ExtractionResult:
    workdir: Path
    full_text: Path
    metadata_path: Path
    metadata: dict[str, Any]
    log: str = ""

    def chapters(self) -> list[dict[str, Any]]:
        return chapters_from_metadata(self.metadata, self.full_text)


def run_extraction(sources: list[Path], mode: str, workdir: Path) -> ExtractionResult:
    """Run the official extractor into ``workdir`` (it must not exist yet).

    There is no fallback: if the core cannot extract the document, the Studio
    shows the core's error instead of extracting it some other way.
    """
    script = extractor_script()
    if not script.is_file():
        raise CoreError("extractor_missing", f"{script} not found")
    workdir = workdir.resolve()
    workdir.parent.mkdir(parents=True, exist_ok=True)

    cmd = [
        python_bin(),
        str(script),
        *[str(p) for p in sources],
        "--mode",
        "technical" if mode == "technical" else "text",
        "--install-missing",
        "no",
    ]
    env = os.environ.copy()
    env["BOOK_SKILL_WORKDIR"] = str(workdir)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["BOOK_TO_SKILL_STUDIO"] = "1"  # no "try the Studio" tip inside the Studio
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=EXTRACT_TIMEOUT_SECONDS,
            check=False,
            env=env,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired as exc:
        raise CoreError("extract_timeout", str(exc)) from exc

    output = (proc.stdout or "") + "\n" + (proc.stderr or "")
    if proc.returncode != 0:
        raise CoreError("extract_failed", _tail(output, 1500))

    paths = {m.group(1): Path(m.group(2)).resolve() for m in _PATH_LINE_RE.finditer(proc.stdout or "")}
    full_text = paths.get("Text", workdir / "full_text.txt")
    meta_path = paths.get("Meta", workdir / "metadata.json")
    for candidate in (full_text, meta_path):
        # The extractor must write where the Studio told it to, nowhere else.
        if workdir not in candidate.parents or not candidate.is_file():
            raise CoreError("extract_failed", f"unexpected output path: {candidate}")
    try:
        metadata = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CoreError("extract_failed", f"metadata.json unreadable: {exc}") from exc
    return ExtractionResult(
        workdir=workdir,
        full_text=full_text,
        metadata_path=meta_path,
        metadata=metadata,
        log=_tail(proc.stdout, 1500),
    )


def chapters_from_metadata(metadata: dict[str, Any], full_text: Path | None = None) -> list[dict[str, Any]]:
    """Chapters as the core detected them (top-level ``chapter_ranges``)."""
    ranges = metadata.get("chapter_ranges") or []
    lines: list[str] = []
    if full_text is not None and full_text.is_file():
        lines = full_text.read_text(encoding="utf-8", errors="replace").splitlines()
    chapters = []
    for idx, item in enumerate(ranges, start=1):
        try:
            start = int(item.get("start_line"))
            end = int(item.get("end_line"))
        except (TypeError, ValueError):
            continue
        body = "\n".join(lines[start - 1 : end]) if lines else ""
        chapters.append(
            {
                "index": idx,
                "title": str(item.get("title") or f"Chapter {idx}")[:120],
                "start_line": start,
                "end_line": end,
                "char_count": len(body),
                "start_page": None,
                "excerpt": re.sub(r"\s+", " ", body)[:180],
            }
        )
    return chapters


# --------------------------------------------------------------------------
# Gates
# --------------------------------------------------------------------------


@dataclass
class GateResult:
    name: str
    passed: bool
    exit_code: int | None
    output: str = ""
    skipped: bool = False
    reason: str = ""


@dataclass
class QualityReport:
    slug: str
    kind: str  # compile | edit | import | recheck
    checked_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    gates: list[GateResult] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        ran = [g for g in self.gates if not g.skipped]
        return bool(ran) and all(g.passed for g in ran)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["passed"] = self.passed
        return data


def _run_tool(name: str, args: list[str]) -> GateResult:
    script = core_path("tools", f"{name}.py")
    if not script.is_file():
        return GateResult(name=name, passed=False, exit_code=None, reason="tool_missing")
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    try:
        proc = subprocess.run(
            [python_bin(), str(script), *args],
            capture_output=True,
            text=True,
            timeout=GATE_TIMEOUT_SECONDS,
            check=False,
            env=env,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        return GateResult(name=name, passed=False, exit_code=None, reason="timeout")
    output = _tail(((proc.stdout or "") + "\n" + (proc.stderr or "")).strip())
    return GateResult(name=name, passed=proc.returncode == 0, exit_code=proc.returncode, output=output)


def run_format_and_scan(skill_dir: Path) -> list[GateResult]:
    """The two gates that need only the skill folder (used after edits and imports)."""
    return [
        _run_tool("validate_skill", [str(skill_dir / "SKILL.md")]),
        _run_tool("scan_generated_skill", [str(skill_dir)]),
    ]


def check_no_local_paths(skill_dir: Path, forbidden: list[str]) -> GateResult:
    """Studio check: the skill must not point at this machine's work folders
    (e.g. the extraction work directory, which the Studio deletes)."""
    hits = []
    for path in sorted(skill_dir.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in {".md", ".json", ".txt"}:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for lineno, line in enumerate(text.splitlines(), start=1):
            if any(f and f in line for f in forbidden):
                hits.append(f"{path.relative_to(skill_dir)}:{lineno}: {line.strip()[:160]}")
    if hits:
        return GateResult(
            name="studio_local_paths", passed=False, exit_code=1,
            output="\n".join(hits[:20]), reason="local_path_in_skill",
        )
    return GateResult(name="studio_local_paths", passed=True, exit_code=0)


def run_compile_gates(
    skill_dir: Path, extraction: ExtractionResult, forbidden_paths: list[str] | None = None
) -> list[GateResult]:
    """All gates of the official flow, in order, plus the Studio's own path
    check. Provenance is written only when every check before it passed."""
    results = run_format_and_scan(skill_dir)
    if forbidden_paths:
        results.append(check_no_local_paths(skill_dir, forbidden_paths))

    grounding = extraction.workdir / "grounding.json"
    if grounding.is_file():
        results.append(
            _run_tool(
                "ground_check",
                [str(skill_dir), "--source", str(extraction.full_text), "--grounding", str(grounding)],
            )
        )
    else:
        # GENERATION.md Step 7 requires grounding.json; without it the fidelity
        # gate cannot run, so the skill is not accepted.
        results.append(
            GateResult(name="ground_check", passed=False, exit_code=None, reason="grounding_missing")
        )

    if all(r.passed for r in results):
        results.append(
            _run_tool("write_skill_provenance", [str(extraction.metadata_path), str(skill_dir)])
        )
    else:
        results.append(
            GateResult(
                name="write_skill_provenance",
                passed=False,
                exit_code=None,
                skipped=True,
                reason="previous_gate_failed",
            )
        )
    return results


# --------------------------------------------------------------------------
# Gate reports (Quality Center data)
# --------------------------------------------------------------------------


def _report_path(slug: str) -> Path:
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}", slug or ""):
        raise ValueError("invalid slug")
    base = os.path.realpath(str(QUALITY_DIR))
    fullpath = os.path.realpath(os.path.normpath(os.path.join(base, slug + ".json")))
    if not fullpath.startswith(base + os.sep):
        raise ValueError("invalid slug")
    return Path(fullpath)


def save_report(report: QualityReport) -> None:
    QUALITY_DIR.mkdir(parents=True, exist_ok=True)
    _report_path(report.slug).write_text(
        json.dumps(report.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8"
    )


def load_report(slug: str) -> dict[str, Any] | None:
    try:
        path = _report_path(slug)
    except ValueError:
        return None
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.warning("Unreadable gate report", exc_info=True)
        return None


def delete_report(slug: str) -> None:
    try:
        _report_path(slug).unlink(missing_ok=True)
    except (OSError, ValueError):
        logger.warning("Could not delete gate report", exc_info=True)
