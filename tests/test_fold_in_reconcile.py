"""Pin the reconciliation rules in the Update / Fold-in pattern merge (issue #367).

The Update / Fold-in workflow is prose executed by the agent (GENERATION.md);
no Python code merges patterns. The rules are therefore asserted against the
prose, the same way tests/test_publish_visibility_gate.py pins the Step 11 gate.
These tests are offline and deterministic: no model is called.

Not measured: nothing in this repository has measured whether reconciling
techniques this way improves generated skills (fewer redundant techniques,
retained conditions, or output quality). The rules are instructions only and
claim no behavioral superiority over the chapter-level merge they extend.
"""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
GENERATION_MD = REPO_ROOT / "GENERATION.md"


def _fold_in_section() -> str:
    text = GENERATION_MD.read_text(encoding="utf-8")
    start = text.index("## Update / Fold-in Workflow")
    end = text.index("\n## ", start + 1)
    return text[start:end]


def _patterns_merge() -> str:
    section = _fold_in_section()
    start = section.index("- **Merge patterns.md**:")
    end = section.index("- **Merge cheatsheet.md**:")
    return section[start:end]


def test_patterns_merge_defines_the_four_reconciliation_classes():
    merge = _patterns_merge()
    for label in ("**Equivalent**", "**Compatible extension**", "**Independent**", "**Unresolved**"):
        assert label in merge, f"missing reconciliation class {label}"


def test_equivalent_keeps_one_entry_and_both_sources():
    merge = _patterns_merge()
    equivalent = merge.split("**Equivalent**", 1)[1].split("**Compatible extension**", 1)[0]
    assert "Keep one entry" in equivalent
    assert "both sources" in equivalent
    assert "condition" in equivalent


def test_compatible_extension_keeps_original_and_new_conditions():
    merge = _patterns_merge()
    ext = merge.split("**Compatible extension**", 1)[1].split("**Independent**", 1)[0]
    assert "original conditions" in ext
    assert "labeled with its source" in ext


def test_independent_patterns_are_not_merged_by_topic():
    merge = _patterns_merge()
    indep = merge.split("**Independent**", 1)[1].split("**Unresolved**", 1)[0]
    assert "even when the titles are similar" in indep
    assert "not by shared topic" in merge


def test_unresolved_differences_are_surfaced_not_silently_merged():
    merge = _patterns_merge()
    unres = merge.split("**Unresolved**", 1)[1]
    assert "Keep both versions" in unres
    assert "silently" in unres


def test_prior_attributions_and_conditions_are_never_dropped():
    merge = _patterns_merge()
    assert "Never drop" in merge
    assert "attribution" in merge


def test_fold_in_section_states_the_reconciliation_is_not_measured():
    section = _fold_in_section()
    assert "Not measured" in section
    assert "superior" not in section.lower()


def test_no_new_schema_or_dependency_is_introduced_by_the_rules():
    merge = _patterns_merge()
    lowered = merge.lower()
    assert "ledger" not in lowered
    assert "schema" not in lowered
    assert "dependency" not in lowered
