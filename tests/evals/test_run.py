"""Tests for the PD-04 offline evaluation runner."""
from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest

ROOT = Path(__file__).resolve().parents[2]
EVALS_DIR = ROOT / "tools" / "evals"
FIXTURE = ROOT / "evals" / "fixtures" / "replay_trajectories.json"
CHECKED_IN_CONFIG = ROOT / "evals" / "fixtures" / "pd04_run_config.json"

sys.path.insert(0, str(EVALS_DIR))


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec is not None and spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


manifest = _load("manifest", EVALS_DIR / "manifest.py")
replay = _load("replay", EVALS_DIR / "replay.py")
run = _load("eval_run", EVALS_DIR / "run.py")


def _init_repo(
    tmp_path: Path,
    *,
    budgets: dict | None = None,
    fixture_override: dict | None = None,
    adapter_override: dict | None = None,
) -> tuple[Path, Path, Path]:
    if shutil.which("git") is None:
        pytest.skip("git is required for git-ignored workdir tests")
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    (repo / ".gitignore").write_text(".eval-work/\n", encoding="utf-8")

    fixture_path = repo / "replay_trajectories.json"
    if fixture_override is not None:
        fixture_path.write_text(json.dumps(fixture_override), encoding="utf-8")
    else:
        fixture_path.write_bytes(FIXTURE.read_bytes())

    config = {
        "sources": [{"id": "replay-trajectories", "path": "replay_trajectories.json"}],
        "condition": "fixture-replay",
        "question_set_hash": "pd-replay-fixture-v1",
        "models": {"answer": "unsupported"},
        "harness_id": "fixture-replay",
        "prompt_hashes": {"answer": "none"},
        "config_hashes": {"runner": "pd04-offline-v1"},
        "seed": "unsupported",
        "repetition": 1,
        "budgets": budgets or {"max_calls": 10, "max_input_tokens": 100, "max_output_tokens": 50},
        "artifacts": ".eval-work",
        "results": ".eval-work/result.json",
        "reason": "PD-04 unit test",
        "decision": "none",
        "adapter": adapter_override or {"type": "fixture-replay", "fixture": "replay_trajectories.json"},
    }
    config_path = repo / "run_config.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    return repo, config_path, fixture_path


def test_dry_run_prints_plan_without_calling_adapter(tmp_path: Path, capsys):
    repo, config_path, _ = _init_repo(tmp_path)
    work_dir = repo / ".eval-work" / "dry"

    with mock.patch.object(run.FixtureReplayAdapter, "trajectories") as trajectories:
        rc = run.main([str(config_path), "--dry-run", "--work-dir", str(work_dir)])

    assert rc == 0
    trajectories.assert_not_called()
    assert not work_dir.exists()

    plan = json.loads(capsys.readouterr().out)
    assert plan["dry_run"] is True
    assert plan["planned_model_calls"] == 0
    assert plan["capabilities"] == {
        "files_opened_observable": True,
        "activation_observable": False,
        "tokens_observable": True,
        "forced_activation_supported": False,
    }


def test_full_run_matches_replay_score_and_records_usage(tmp_path: Path):
    repo, config_path, fixture_path = _init_repo(tmp_path)
    work_dir = repo / ".eval-work" / "full"

    rc = run.main([str(config_path), "--work-dir", str(work_dir)])
    assert rc == 0

    manifest_file = work_dir / "manifest.json"
    result_file = work_dir / "result.json"
    assert manifest_file.is_file()
    assert result_file.is_file()

    result = json.loads(result_file.read_text(encoding="utf-8"))
    assert result["schema_version"] == "pd-run-result/v1"
    assert result["status"] == "completed"
    assert result["reason"] is None
    assert result["budget"]["consumed"] == {"calls": 7, "input_tokens": 50, "output_tokens": 18}
    assert result["budget"]["observations"] == {"calls": 4, "input_tokens": 4, "output_tokens": 4}
    assert result["budget"]["exceeded"] == []
    assert result["budget"]["stopped_after"] is None

    expected_replay = replay.replay(fixture_path)
    expected_score = {k: v for k, v in expected_replay.items() if k in ("questions", "aggregate")}
    assert manifest.canonical_json(result["score"]) == manifest.canonical_json(expected_score)


def test_budget_gate_stops_on_exceed_and_writes_outputs(tmp_path: Path):
    repo, config_path, _ = _init_repo(
        tmp_path,
        budgets={"max_calls": 2, "max_input_tokens": 100, "max_output_tokens": 50},
    )
    work_dir = repo / ".eval-work" / "budget"

    rc = run.main([str(config_path), "--work-dir", str(work_dir)])
    assert rc == 1
    assert (work_dir / "manifest.json").is_file()
    assert (work_dir / "result.json").is_file()

    result = json.loads((work_dir / "result.json").read_text(encoding="utf-8"))
    assert result["status"] == "budget_exceeded"
    assert result["budget"]["exceeded"] == ["max_calls"]
    assert result["budget"]["stopped_after"] == "02-wrong-routing"
    assert len(result["score"]["questions"]) == 2


def test_refuses_when_tokens_unobservable_before_adapter_runs(tmp_path: Path):
    repo, config_path, _ = _init_repo(tmp_path)
    work_dir = repo / ".eval-work" / "unobservable-tokens"

    with mock.patch.dict(run.FixtureReplayAdapter.capabilities, {"tokens_observable": False}), \
         mock.patch.object(run.FixtureReplayAdapter, "trajectories") as trajectories:
        rc = run.main([str(config_path), "--work-dir", str(work_dir)])

    assert rc == 1
    trajectories.assert_not_called()
    assert (work_dir / "manifest.json").is_file()
    result = json.loads((work_dir / "result.json").read_text(encoding="utf-8"))
    assert result["status"] == "refused"
    assert result["score"] is None


def test_refuses_when_max_cost_usd_set_with_unobservable_cost(tmp_path: Path):
    repo, config_path, _ = _init_repo(
        tmp_path,
        budgets={"max_calls": 10, "max_input_tokens": 100, "max_output_tokens": 50, "max_cost_usd": 0.5},
    )
    work_dir = repo / ".eval-work" / "unobservable-cost"

    with mock.patch.object(run.FixtureReplayAdapter, "trajectories") as trajectories:
        rc = run.main([str(config_path), "--work-dir", str(work_dir)])

    assert rc == 1
    trajectories.assert_not_called()
    result = json.loads((work_dir / "result.json").read_text(encoding="utf-8"))
    assert result["status"] == "refused"
    assert result["score"] is None


def test_refuses_unignored_or_outside_git_work_dir(tmp_path: Path, capsys):
    repo, config_path, _ = _init_repo(tmp_path)

    not_ignored = repo / "not-ignored"
    rc1 = run.main([str(config_path), "--work-dir", str(not_ignored)])
    assert rc1 == 2
    assert not not_ignored.exists()
    assert "git-ignored" in capsys.readouterr().err

    outside_dir = tmp_path / "outside-repo"
    rc2 = run.main([str(config_path), "--work-dir", str(outside_dir)])
    assert rc2 == 2
    assert not outside_dir.exists()
    assert "git-ignored" in capsys.readouterr().err


def test_deterministic_result_bytes_across_runs(tmp_path: Path):
    repo, config_path, _ = _init_repo(tmp_path)
    work_a = repo / ".eval-work" / "run-a"
    work_b = repo / ".eval-work" / "run-b"

    assert run.main([str(config_path), "--work-dir", str(work_a)]) == 0
    assert run.main([str(config_path), "--work-dir", str(work_b)]) == 0

    bytes_a = (work_a / "result.json").read_bytes()
    bytes_b = (work_b / "result.json").read_bytes()
    assert bytes_a == bytes_b
    assert json.loads(bytes_a)["run_id"] == json.loads(bytes_b)["run_id"]


def test_malformed_fixture_records_error_status_and_writes_outputs(tmp_path: Path):
    repo, config_path, _ = _init_repo(
        tmp_path,
        fixture_override={"schema_version": "wrong/v99", "fixture_version": "1", "trajectories": []},
    )
    work_dir = repo / ".eval-work" / "malformed"

    rc = run.main([str(config_path), "--work-dir", str(work_dir)])
    assert rc == 1
    assert (work_dir / "manifest.json").is_file()
    result = json.loads((work_dir / "result.json").read_text(encoding="utf-8"))
    assert result["status"] == "error"
    assert result["score"] is None
    assert "schema_version" in result["reason"]


def test_checked_in_config_dry_run_succeeds(capsys):
    rc = run.main([str(CHECKED_IN_CONFIG), "--dry-run"])
    assert rc == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["dry_run"] is True
    assert plan["adapter"] == "fixture-replay"
    assert not (ROOT / ".eval-work" / plan["run_id"][:16]).exists()
