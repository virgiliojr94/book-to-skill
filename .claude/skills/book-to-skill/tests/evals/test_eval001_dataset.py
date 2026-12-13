"""Offline checks for the EVAL-001 dataset (issue #374).

No network, no model. The holdout checks read a private directory outside git
(override with EVAL001_HOLDOUT_DIR). When it is absent they skip with a reason.
This file contains no holdout text or ids.
"""
import ast
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from tools.evals import dataset as D  # noqa: E402

DS = ROOT / "evals" / "datasets" / "eval001"
CORPUS = DS / "corpus"
HOLDOUT_DIR = Path(os.environ.get("EVAL001_HOLDOUT_DIR", Path.home() / "book-to-skill-work" / "private-holdout"))
THRESHOLD = 0.35


def _load(name):
    return json.loads((DS / name).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def dev_tasks():
    return _load("tasks.dev.json")["tasks"]


def _family_counts(tasks):
    counts = {}
    for t in tasks:
        counts[t["family"]] = counts.get(t["family"], 0) + 1
    return counts


def _trigger_polarity(tasks):
    counts = {}
    for t in tasks:
        if t["family"] == "trigger":
            counts[t["polarity"]] = counts.get(t["polarity"], 0) + 1
    return counts


def test_dev_counts(dev_tasks):
    assert len(dev_tasks) == 100
    assert _family_counts(dev_tasks) == {"rules": 42, "grounding": 26, "trigger": 16, "multi_section": 16}
    assert _trigger_polarity(dev_tasks) == {"positive": 8, "negative": 8}


def test_dev_enums_and_schema(dev_tasks):
    assert _load("tasks.dev.json")["schema_version"] == D.TASK_SCHEMA_VERSION
    errors = [e for t in dev_tasks for e in D.validate_record(t)]
    assert errors == []
    for t in dev_tasks:
        assert t["split"] == "dev"
        assert t["provenance"]["origin"] == "synthetic_original"


def test_dev_ids_and_questions_unique(dev_tasks):
    ids = [t["task_id"] for t in dev_tasks]
    assert len(ids) == len(set(ids))
    questions = [D.normalize(t["question"]) for t in dev_tasks]
    assert len(questions) == len(set(questions))


def test_task_hashes_recompute(dev_tasks):
    for t in dev_tasks:
        assert t["task_sha256"] == D.record_sha256(t), t["task_id"]


def test_source_refs_resolve_to_corpus(dev_tasks):
    chapters = {}
    for path in CORPUS.glob("*.md"):
        text = path.read_text(encoding="utf-8")
        chapters[path.stem] = (
            set(re.findall(r"^## (ch-\d+) ", text, re.M)),
            set(re.findall(r"^### (sec-\d+\.\d+) ", text, re.M)),
        )
    for t in dev_tasks:
        assert t["source_refs"], t["task_id"]
        for ref in t["source_refs"]:
            doc = ref["source_id"]
            assert doc in chapters, (t["task_id"], doc)
            chapter_set, anchor_set = chapters[doc]
            assert ref["chapter_id"] in chapter_set, (t["task_id"], ref)
            assert ref["anchor"] in anchor_set, (t["task_id"], ref)


def test_source_sha_matches_corpus(dev_tasks):
    for t in dev_tasks:
        path = CORPUS / f"{t['source_refs'][0]['source_id']}.md"
        assert t["provenance"]["source_sha256"] == D.sha256_bytes(path.read_bytes())


def test_calibration_ids_subset_and_composition(dev_tasks):
    cal = _load("calibration_ids.json")
    by_id = {t["task_id"]: t for t in dev_tasks}
    assert len(cal["task_ids"]) == 16
    assert set(cal["task_ids"]) <= set(by_id)
    assert "trigger" in cal["excluded_families"]
    assert all(by_id[i]["family"] != "trigger" for i in cal["task_ids"])
    fams = {}
    for i in cal["task_ids"]:
        fams[by_id[i]["family"]] = fams.get(by_id[i]["family"], 0) + 1
    assert fams == {"rules": 8, "grounding": 5, "multi_section": 3}


def test_threshold_record_is_dev_only_and_consistent():
    rec = _load("threshold_calibration.json")
    assert rec["split_used"] == "dev only"
    assert rec["holdout_read_for_this_decision"] is False
    assert rec["chosen_threshold"] == THRESHOLD
    assert rec["data"]["max"] < rec["chosen_threshold"]
    assert rec["paraphrase_check"]["detected_at_threshold_0_35"] == 0


def test_repo_manifest_hashes_match():
    manifest = _load("manifest.json")
    assert manifest["schema_version"] == "pd-dataset-manifest/v1"
    for rel, digest in manifest["file_sha256"].items():
        assert D.sha256_bytes((DS / rel).read_bytes()) == digest, rel


def test_repo_manifest_set_hash_matches(dev_tasks):
    manifest = _load("manifest.json")
    assert manifest["dev_set_sha256"] == D.set_sha256(dev_tasks)
    assert manifest["counts"]["total"] == 100


def test_dataset_module_has_no_network_imports():
    tree = ast.parse((ROOT / "tools" / "evals" / "dataset.py").read_text(encoding="utf-8"))
    banned = {"socket", "urllib", "http", "requests", "httpx", "ssl", "subprocess", "anthropic", "openai"}
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert not (imported & banned), imported & banned


# ---- holdout (private, outside git) ----

holdout_present = HOLDOUT_DIR.is_dir() and (HOLDOUT_DIR / "tasks.holdout.json").is_file()
needs_holdout = pytest.mark.skipif(
    not holdout_present,
    reason=f"private holdout not present at {HOLDOUT_DIR} (set EVAL001_HOLDOUT_DIR); holdout is outside git by design",
)


def _holdout():
    return json.loads((HOLDOUT_DIR / "tasks.holdout.json").read_text(encoding="utf-8"))["tasks"]


def test_holdout_public_manifest_counts():
    man = _load("holdout_manifest.json")
    assert man["counts"]["total"] == 20
    assert man["counts"]["by_family"] == {"rules": 8, "grounding": 5, "trigger": 4, "multi_section": 3}
    assert man["counts"]["trigger_polarity"] == {"positive": 2, "negative": 2}
    assert man["holdout_location"] == "private-local"
    assert man["similarity_threshold"] == THRESHOLD


@needs_holdout
def test_holdout_hashes_and_counts():
    man = _load("holdout_manifest.json")
    tasks = _holdout()
    assert len(tasks) == 20
    assert _family_counts(tasks) == {"rules": 8, "grounding": 5, "trigger": 4, "multi_section": 3}
    assert _trigger_polarity(tasks) == {"positive": 2, "negative": 2}
    assert D.set_sha256(tasks) == man["holdout_set_sha256"]
    assert D.sha256_bytes((HOLDOUT_DIR / "tasks.holdout.json").read_bytes()) == man["file_sha256"]["tasks.holdout.json"]
    for t in tasks:
        assert D.validate_record(t) == [], t["task_id"]
        assert t["split"] == "holdout"


@needs_holdout
def test_holdout_independent_of_dev(dev_tasks):
    hold = _holdout()
    dev_sources = {t["provenance"]["source_sha256"] for t in dev_tasks}
    dev_pairs = {(r["source_id"], r["chapter_id"]) for t in dev_tasks for r in t["source_refs"]}
    dev_gold = {D.normalize(g) for t in dev_tasks for g in t["gold"]["must_contain"]}
    for h in hold:
        assert h["provenance"]["source_sha256"] not in dev_sources, h["task_id"]
        for r in h["source_refs"]:
            assert (r["source_id"], r["chapter_id"]) not in dev_pairs, h["task_id"]
        for g in h["gold"]["must_contain"]:
            assert D.normalize(g) not in dev_gold, h["task_id"]
        for d in dev_tasks:
            assert D.jaccard_3gram(h["question"], d["question"]) < THRESHOLD, (h["task_id"], d["task_id"])


@needs_holdout
def test_holdout_strings_absent_from_tracked_files():
    tasks = _holdout()
    needles = set()
    for t in tasks:
        needles.add(t["task_id"])
        needles.add(t["question"])
        needles.update(g for g in t["gold"]["must_contain"] if len(g) >= 6)
    listed = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    hits = []
    for rel in listed:
        path = ROOT / rel
        if not path.is_file() or path.suffix in {".png", ".jpg", ".pdf", ".epub", ".docx"}:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for needle in needles:
            if needle and needle in text:
                hits.append((rel, needle[:20]))
    assert hits == [], hits
