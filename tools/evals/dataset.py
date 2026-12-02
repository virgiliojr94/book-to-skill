"""Offline helpers for the EVAL-001 dataset (pd-dataset/v1 proposal, spec section 3).

Stdlib only. No network, no model calls.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from typing import Any, Dict, List, Set, Tuple

TASK_SCHEMA_VERSION = "pd-dataset/v1"
MANIFEST_SCHEMA_VERSION = "pd-dataset-manifest/v1"

FAMILIES = ("rules", "grounding", "trigger", "multi_section")
POLARITIES = ("positive", "negative")
OUTCOMES = ("answer", "abstain", "trigger", "no_trigger")
SPLITS = ("dev", "holdout")
ORIGINS = ("synthetic_original", "public_domain_authorized", "licensed_authorized")
STATUSES = ("draft", "validated")

_NON_ALNUM = re.compile(r"[^0-9a-z]+")


def normalize(text: str) -> str:
    """Accent-free, casefolded, punctuation-free, single-spaced text."""
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(_NON_ALNUM.sub(" ", stripped.casefold()).split())


def word_trigrams(text: str) -> Set[Tuple[str, str, str]]:
    words = normalize(text).split()
    return {tuple(words[i : i + 3]) for i in range(len(words) - 2)}


def jaccard_3gram(left: str, right: str) -> float:
    """Jaccard similarity over normalized word 3-grams, in [0, 1]."""
    a, b = word_trigrams(left), word_trigrams(right)
    if not a or not b:
        return 1.0 if normalize(left) == normalize(right) else 0.0
    return len(a & b) / len(a | b)


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def record_sha256(record: Dict[str, Any]) -> str:
    """Hash of a task record with its own task_sha256 field excluded."""
    body = {key: value for key, value in record.items() if key != "task_sha256"}
    return sha256_bytes(canonical_json(body).encode("utf-8"))


def set_sha256(records: List[Dict[str, Any]]) -> str:
    """Hash of a task array ordered by task_id (spec section 6, item 6)."""
    ordered = sorted(records, key=lambda rec: rec["task_id"])
    return sha256_bytes(canonical_json(ordered).encode("utf-8"))


def validate_record(record: Dict[str, Any]) -> List[str]:
    """Return human-readable schema errors for one task record (empty list = valid)."""
    errors: List[str] = []
    required = (
        "task_id", "split", "family", "polarity", "question", "expected_outcome",
        "source_refs", "gold", "rubric", "provenance", "status", "task_sha256",
    )
    for key in required:
        if key not in record:
            errors.append(f"{record.get('task_id', '?')}: missing {key}")
    if errors:
        return errors
    task_id = record["task_id"]
    if record["split"] not in SPLITS:
        errors.append(f"{task_id}: split {record['split']!r} not in enum")
    if record["family"] not in FAMILIES:
        errors.append(f"{task_id}: family {record['family']!r} not in enum")
    if record["polarity"] not in POLARITIES:
        errors.append(f"{task_id}: polarity {record['polarity']!r} not in enum")
    if record["expected_outcome"] not in OUTCOMES:
        errors.append(f"{task_id}: expected_outcome {record['expected_outcome']!r} not in enum")
    if record["family"] == "trigger":
        expected = {"positive": "trigger", "negative": "no_trigger"}.get(record["polarity"])
        if record["expected_outcome"] != expected:
            errors.append(f"{task_id}: trigger polarity {record['polarity']} needs outcome {expected}")
    elif record["polarity"] != "positive":
        errors.append(f"{task_id}: non-trigger family must have polarity positive")
    if record["provenance"].get("origin") not in ORIGINS:
        errors.append(f"{task_id}: origin not in enum")
    if record["status"] not in STATUSES:
        errors.append(f"{task_id}: status not in enum")
    if not record["rubric"].get("criteria"):
        errors.append(f"{task_id}: rubric has no criteria")
    if record["task_sha256"] != record_sha256(record):
        errors.append(f"{task_id}: task_sha256 mismatch")
    return errors
