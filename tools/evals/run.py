#!/usr/bin/env python3
"""Run one offline progressive-disclosure evaluation condition with hard budget gates.

Usage: python3 tools/evals/run.py CONFIG [--dry-run] [--work-dir PATH]

Note: Unknown per-trajectory usage in a synthetic replay fixture is recorded via
``budget.observations`` rather than treated as a failure; a future live adapter
must enforce observable usage ceilings cleanly and must not rely on partial counts.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any, Dict, Iterable, List, Optional

from manifest import build_manifest, canonical_json
from replay import load_fixture
from score import UNKNOWN, score, score_trajectory

RESULT_SCHEMA_VERSION = "pd-run-result/v1"


class FixtureReplayAdapter:
    """Offline fixture/replay adapter backed by tools/evals/replay.py."""

    name = "fixture-replay"
    capabilities: Dict[str, bool] = {
        "files_opened_observable": True,
        "activation_observable": False,
        "tokens_observable": True,
        "forced_activation_supported": False,
    }
    cost_observable = False

    def __init__(self, fixture_path: Path) -> None:
        self.fixture_path = fixture_path
        self.fixture_version: Optional[str] = None

    def planned_model_calls(self) -> int:
        """Offline fixture replay never invokes a live model."""
        return 0

    def trajectories(self) -> Iterable[Dict[str, Any]]:
        """Yield trajectories from the configured replay fixture in order."""
        fixture = load_fixture(self.fixture_path)
        self.fixture_version = str(fixture.get("fixture_version", ""))
        yield from fixture["trajectories"]


def _nearest_existing_dir(path: Path) -> Optional[Path]:
    candidate = path
    while not candidate.exists():
        parent = candidate.parent
        if parent == candidate:
            return None
        candidate = parent
    return candidate if candidate.is_dir() else candidate.parent


def _git_toplevel(start_dir: Path) -> Optional[Path]:
    existing = _nearest_existing_dir(start_dir)
    if existing is None:
        return None
    try:
        res = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=existing,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0 or not res.stdout.strip():
        return None
    return Path(res.stdout.strip()).resolve()


def _check_git_ignored(work_dir: Path) -> tuple[bool, Optional[Path]]:
    """Verify that *work_dir* lies inside a git work tree and is git-ignored."""
    toplevel = _git_toplevel(work_dir)
    if toplevel is None:
        return False, None
    try:
        rel = work_dir.resolve().relative_to(toplevel)
    except ValueError:
        return False, toplevel
    rel_posix = rel.as_posix()
    if rel_posix in {"", "."}:
        return False, toplevel
    try:
        res = subprocess.run(
            ["git", "check-ignore", "-q", "--", rel_posix],
            cwd=toplevel,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False, toplevel
    return res.returncode == 0, toplevel


def _write_outputs(work_dir: Path, manifest: Dict[str, Any], result: Dict[str, Any]) -> None:
    work_dir.mkdir(parents=True, exist_ok=True)
    (work_dir / "manifest.json").write_text(canonical_json(manifest) + "\n", encoding="utf-8")
    (work_dir / "result.json").write_text(canonical_json(result) + "\n", encoding="utf-8")


def _load_and_validate(config_path: Path) -> tuple[Dict[str, Any], Dict[str, Any], Path]:
    if not config_path.is_file():
        raise ValueError(f"config file not found: {config_path}")
    config = json.loads(config_path.read_text(encoding="utf-8"))
    if not isinstance(config, dict):
        raise ValueError("config top level must be an object")

    adapter_cfg = config.get("adapter")
    if not isinstance(adapter_cfg, dict):
        raise ValueError("config.adapter must be an object")
    adapter_type = adapter_cfg.get("type")
    if adapter_type != FixtureReplayAdapter.name:
        raise ValueError(f"unsupported adapter.type: {adapter_type!r}")
    fixture_rel = adapter_cfg.get("fixture")
    if not isinstance(fixture_rel, str) or not fixture_rel.strip():
        raise ValueError("config.adapter.fixture must be a non-empty string")

    config_dir = config_path.resolve().parent
    fixture_path = (config_dir / fixture_rel).resolve()
    if not fixture_path.is_file():
        raise ValueError(f"adapter fixture not found: {fixture_rel}")

    manifest = build_manifest(config, config_dir)
    return config, manifest, fixture_path


def _resolve_work_dir(
    work_dir_arg: Optional[Path],
    config_dir: Path,
    run_id: str,
) -> tuple[Path, str]:
    if work_dir_arg is not None:
        work_dir_abs = (Path.cwd() / work_dir_arg).resolve()
        return work_dir_abs, work_dir_arg.as_posix()

    toplevel = _git_toplevel(config_dir)
    if toplevel is None:
        fallback = (config_dir / ".eval-work" / run_id[:16]).resolve()
        return fallback, f".eval-work/{run_id[:16]}"

    default_rel = Path(".eval-work") / run_id[:16]
    return (toplevel / default_rel).resolve(), default_rel.as_posix()


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path, help="evaluation run config JSON")
    parser.add_argument("--dry-run", action="store_true", help="print execution plan without running adapter")
    parser.add_argument("--work-dir", type=Path, help="git-ignored directory for manifest/result outputs")
    args = parser.parse_args(argv)

    try:
        _, manifest, fixture_path = _load_and_validate(args.config)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    config_dir = args.config.resolve().parent
    work_dir_abs, work_dir_display = _resolve_work_dir(args.work_dir, config_dir, manifest["run_id"])
    ignored, toplevel = _check_git_ignored(work_dir_abs)
    if not ignored:
        print("error: work dir must be git-ignored", file=sys.stderr)
        return 2
    if args.work_dir is not None and toplevel is not None:
        try:
            work_dir_display = Path(os.path.relpath(work_dir_abs, toplevel)).as_posix()
        except ValueError:
            pass

    adapter = FixtureReplayAdapter(fixture_path)
    caps = dict(adapter.capabilities)
    budgets = manifest["budgets"]

    if args.dry_run:
        plan = {
            "dry_run": True,
            "run_id": manifest["run_id"],
            "condition": manifest["condition"],
            "adapter": adapter.name,
            "capabilities": caps,
            "budgets": budgets,
            "planned_model_calls": adapter.planned_model_calls(),
            "work_dir": work_dir_display,
        }
        sys.stdout.write(canonical_json(plan) + "\n")
        return 0

    refusal_reason: Optional[str] = None
    if not caps.get("tokens_observable", False):
        refusal_reason = "adapter declares tokens/calls unobservable while hard ceilings are configured"
    elif "max_cost_usd" in budgets and not adapter.cost_observable:
        refusal_reason = "adapter declares cost unobservable while max_cost_usd ceiling is configured"

    if refusal_reason is not None:
        result = {
            "schema_version": RESULT_SCHEMA_VERSION,
            "run_id": manifest["run_id"],
            "status": "refused",
            "reason": refusal_reason,
            "condition": manifest["condition"],
            "adapter": adapter.name,
            "capabilities": caps,
            "budget": {
                "ceilings": budgets,
                "consumed": {"calls": 0, "input_tokens": 0, "output_tokens": 0},
                "observations": {"calls": 0, "input_tokens": 0, "output_tokens": 0},
                "exceeded": [],
                "stopped_after": None,
                "cost": "unobservable",
            },
            "fixture_version": None,
            "score": None,
        }
        _write_outputs(work_dir_abs, manifest, result)
        return 1

    processed: List[Dict[str, Any]] = []
    consumed = {"calls": 0, "input_tokens": 0, "output_tokens": 0}
    exceeded: List[str] = []
    stopped_after: Optional[str] = None
    status = "completed"
    reason: Optional[str] = None

    try:
        for trajectory in adapter.trajectories():
            scored = score_trajectory(trajectory)
            processed.append(trajectory)
            usage = scored["usage"]
            for usage_key in ("calls", "input_tokens", "output_tokens"):
                value = usage[usage_key]
                if value != UNKNOWN:
                    consumed[usage_key] += value
            exceeded = sorted(
                ceiling
                for usage_key, ceiling in (
                    ("calls", "max_calls"),
                    ("input_tokens", "max_input_tokens"),
                    ("output_tokens", "max_output_tokens"),
                )
                if consumed[usage_key] > budgets[ceiling]
            )
            if exceeded:
                status = "budget_exceeded"
                stopped_after = str(scored["question_id"])
                reason = f"hard ceiling exceeded: {', '.join(exceeded)}"
                break
    except (OSError, json.JSONDecodeError, ValueError, KeyError, TypeError) as exc:
        status = "error"
        reason = str(exc)

    scored_output = score(processed) if processed else None
    observations = (
        scored_output["aggregate"]["usage_observations"]
        if scored_output is not None
        else {"calls": 0, "input_tokens": 0, "output_tokens": 0}
    )

    result = {
        "schema_version": RESULT_SCHEMA_VERSION,
        "run_id": manifest["run_id"],
        "status": status,
        "reason": reason,
        "condition": manifest["condition"],
        "adapter": adapter.name,
        "capabilities": caps,
        "budget": {
            "ceilings": budgets,
            "consumed": consumed,
            "observations": observations,
            "exceeded": exceeded,
            "stopped_after": stopped_after,
            "cost": "unobservable",
        },
        "fixture_version": adapter.fixture_version,
        "score": scored_output,
    }
    _write_outputs(work_dir_abs, manifest, result)
    return 0 if status == "completed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
