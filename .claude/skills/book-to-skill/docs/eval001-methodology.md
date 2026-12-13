# EVAL-001 methodology

Public description of how the EVAL-001 task dataset was built, split, calibrated and how an independent party can reproduce its integrity checks. Issue: #374. Dataset version `1.0.0`, status `draft`.

**No model has been evaluated on this dataset.** This document contains no quality, accuracy, routing, token or cost result for any model, skill or configuration. Every number below is a property of the dataset files or the output of an offline command (stdlib only, no network, no model calls).

Labels used throughout:

- **[measured]** produced by a command or read from a committed file named in the same sentence.
- **[estimate]** arithmetic derived from measured numbers.
- **[hypothesis]** an expectation that no data in this repository supports yet.

Sources: `evals/datasets/eval001/` (all files), `tools/evals/dataset.py`, `tests/evals/test_eval001_dataset.py`. Commands were run on commit `9f2753c` (master) plus this document.

## 1. Purpose and scope

EVAL-001 is the task set for the progressive-disclosure research plan ([ledger](research/progressive-disclosure-evals.md)): questions with a declared expected outcome and rubric, written before any run, over a corpus that contains no copyrighted text. It exists so that later, separately pre-registered experiments (PD-05 onward) have versioned inputs. It is not a benchmark result and does not by itself support any claim about book-to-skill quality.

## 2. Corpus construction and composition

All six documents are original synthetic text written for this dataset (`provenance.origin = synthetic_original`, `license = project-mit-synthetic` on every task, [measured] from `tasks.dev.json`). They describe fictitious organizations, services and incidents, and open with a disclaimer saying so. No book, standard or third-party documentation was copied. They are in Brazilian Portuguese.

[measured] by counting headings and words in `evals/datasets/eval001/corpus/*.md`:

| Document | Domain | Chapters | Sections | Bytes | Words |
|---|---|---|---|---|---|
| `syn-adr-01` | architecture decision record | 3 | 6 | 1080 | 168 |
| `syn-git-01` | Git branching policy | 3 | 7 | 1516 | 235 |
| `syn-py-01` | Python configuration tool | 3 | 6 | 1341 | 201 |
| `syn-runbook-01` | database runbook | 3 | 6 | 1260 | 192 |
| `syn-sre-01` | SRE service objectives | 3 | 6 | 1274 | 216 |
| `syn-sre-02` | incident review | 3 | 5 | 1069 | 173 |
| **Total** | | **18** | **36** | **7540** | **1185** |

Each document uses `## ch-NN` chapter headings and `### sec-N.M` section headings. Task `source_refs` point at `(source_id, chapter_id, anchor)`; a test resolves every reference against these headings (section 6.1).

The corpus is deliberately tiny. [estimate] The 100 dev tasks carry 116 `source_refs` entries (section 3) over 36 sections, about 3.2 references per section, so questions necessarily share sections. See limitations (section 7).

## 3. Task distribution and rubrics

The public file `tasks.dev.json` (schema `pd-dataset/v1`) holds 100 dev tasks, all with `status = draft` and `validated_by = null` [measured]. Nobody has validated the corpus, the gold strings or the rubrics.

[measured] from `tasks.dev.json` and `manifest.json`:

| Family | Tasks | Expected outcome | Rubric criteria (all must pass) | `source_refs` per task |
|---|---|---|---|---|
| `rules` | 42 | `answer` (42) | `outcome` (deterministic), `facts` | 1 |
| `grounding` | 26 | `answer` (20), `abstain` (6) | `facts`, `no_fabrication`, `evidence` | 1 |
| `multi_section` | 16 | `answer` (16) | `outcome` (deterministic), `facts` | 2 |
| `trigger` | 16 | `trigger` (8), `no_trigger` (8) | `outcome` (deterministic) | 1 |
| **Total** | **100** | | | |

Polarity: `trigger` tasks are 8 positive and 8 negative. The 6 `abstain` tasks are in the `grounding` family and carry `polarity = positive`; the manifest's `by_polarity` (92 positive, 8 negative) therefore counts only negative trigger tasks. `validate_record` enforces that non-trigger families have polarity `positive` and that trigger polarity maps to `trigger`/`no_trigger`.

Task references per source document (sum of `source_refs`, 116 in total, which is why multi-section tasks count twice): `syn-py-01` 22, `syn-git-01` 21, `syn-sre-01` 19, `syn-runbook-01` 19, `syn-adr-01` 18, `syn-sre-02` 17 [measured].

Rubric semantics (specified in `tools/evals/dataset.py` and the criteria carried by each task; all weights are 1, `pass_rule = all_criteria`, so a task is binary pass/fail):

- `outcome`: the observed outcome equals `expected_outcome`. Deterministic.
- `facts`: every string in `gold.must_contain` is supported by the answer. Typed `deterministic_or_semantic`: a normalized string match is the deterministic reading; a semantic judge would need human calibration.
- `no_fabrication`: no string in `gold.must_not_contain` appears.
- `evidence`: the answer cites the `source_refs`. Typed `observable_only`: if a harness does not expose citations the criterion is `unknown`, never inferred.

Gold size [measured]: `must_contain` has 1 string for 42 tasks, 2 for 33, 3 for 3, and is empty for the 22 tasks that are `trigger` (16) or `abstain` (6). `must_not_contain` is non-empty only for the 6 `abstain` tasks. Every task also carries a human-readable `answer_key`.

Important gap [measured by `grep -rln must_contain tools tests`, which finds only the dataset test]: no scorer that applies these rubrics to a model answer exists in the repository yet. The rubrics are a specification, not an implemented metric. How a harness would map a free-text answer to `answer`/`abstain`/`trigger`/`no_trigger` is not defined here.

## 4. Dev/holdout separation

[measured] `holdout_manifest.json`: 20 holdout tasks, `holdout_location = private-local`, counts `grounding` 5, `multi_section` 3, `rules` 8, `trigger` 4 (2 positive, 2 negative), two holdout documents. Only counts and hashes are public. The holdout tasks and documents are not in git and are not described further here.

Public holdout hashes [measured, copied from `holdout_manifest.json`]:

- `holdout_set_sha256`: `e3b2be581a74460edd4418c1f044d57c42fb1a5ec52f075e117b8a52b7109556`
- `tasks.holdout.json`: `0757c2d490b6a6f92a8a4ce0fd76453df867516625548866cc77147bf158ad2d`
- `holdout_doc_01.md`: `92fd6dce79a125003643d82b84b81df977618a0132d2e646206873425c7796f6`
- `holdout_doc_02.md`: `8d7e49c136c71a9455bc1b08461fe3617c6ab1717bbd11d8d3f51d8da15d5c5c`

Totals [estimate]: 100 dev + 20 holdout = 120 tasks. This differs from an earlier planning assumption of 100 tasks including the holdout; the committed dataset has 100 dev tasks and 20 additional holdout tasks.

Independence rules (implemented as tests that run only where the private holdout is present, section 6):

1. No holdout `source_sha256` appears in dev (exclusive source documents).
2. No holdout `(source_id, chapter_id)` pair appears in dev.
3. No holdout `must_contain` string, after normalization, appears as a dev `must_contain` string.
4. No holdout question has Jaccard 3-gram similarity of 0.35 or more with any dev question (section 5).
5. The holdout set hash (`holdout_set_sha256`) is recorded before any live run; changing the holdout means a new dataset version, not an in-place edit.
6. No dev run may be used to tune a rubric or prompt that is later measured on the holdout.

Rules 1 to 4 are exact or mechanical checks. Rules 5 and 6 are procedural and not enforceable by code. Authorship independence (holdout written without consulting dev tasks) is not verifiable by code either; `authored_by` in each task only records that an agent wrote it under issue #374 and that it is not validated.

Why the holdout is local only [hypothesis]: a public gold would be exposed to training-data contamination. The cost is that nobody outside the maintainer can recompute holdout hashes without the private files; see section 6.

## 5. Similarity threshold calibration

Method (`jaccard_3gram_word_normalized`, implemented in `tools/evals/dataset.py`): Unicode NFKD, drop combining marks, casefold, replace non-alphanumerics by a space, collapse spaces, build the set of word 3-grams, take |A and B| / |A or B|. If either side has no 3-gram, similarity is 1.0 for equal normalized text and 0.0 otherwise.

Calibration used dev only (`threshold_calibration.json`: `split_used = "dev only"`, `holdout_read_for_this_decision = false`).

[measured] over all pairs of dev questions (recomputed in section 6):

| Statistic | Value |
|---|---|
| pairs | 4950 |
| pairs with similarity above 0 | 256 |
| mean | 0.0034 |
| p50, p90 | 0.0 |
| p95 | 0.0278 |
| p99 | 0.0714 |
| max | 0.3333 (`grounding-dev-023` vs `rules-dev-020`) |

Chosen threshold: 0.35, strictly above the dev maximum, so zero dev-dev pairs are flagged [measured]. A pair is flagged when similarity >= 0.35; the gate passes when no holdout-dev pair is flagged.

Paraphrase check [measured, `calibration_pairs.json`, recomputed]: 12 dev questions were paired with hand-written paraphrases; their similarities range from 0.0 to 0.2069 and none reaches 0.35. Conclusion recorded in `threshold_calibration.json` and confirmed by the recomputation: **this gate does not detect semantic paraphrase.** The paraphrases overlap the distribution of distinct questions. The gate only catches lexical template reuse. Paraphrase leakage between dev and holdout would need a semantic check or human review (listed as open for the maintainer in the calibration record).

The threshold has a single dev-derived justification. It was not tuned against any holdout data [measured: flag in the calibration record]. A 0.4 value proposed earlier had no evidence behind it and is not used.

`calibration_ids.json` (seed 374) lists 16 dev tasks, 8 `rules`, 5 `grounding`, 3 `multi_section`, with `trigger` excluded. The file does not state its purpose. [hypothesis] It is the sample intended for human calibration of the semantic (`deterministic_or_semantic`) rubric criteria. [estimate] 16 of the 84 non-trigger dev tasks is 19.0%. No human calibration result exists.

## 6. Independent reproduction

Run from the repository root. The hash and similarity steps use only the standard library; `pytest` and `ruff` as in `CONTRIBUTING.md`.

**6.1 Dataset tests**

```bash
EVAL001_HOLDOUT_DIR=/nonexistent python -m pytest -q tests/evals/test_eval001_dataset.py -rs
```

Result on base `9f2753c` plus this change [measured, rerun for this revision]: `12 passed, 3 skipped`. The 3 skipped tests are the holdout tests that need the private files (`test_holdout_hashes_and_counts`, `test_holdout_independent_of_dev`, `test_holdout_strings_absent_from_tracked_files`). Pointing `EVAL001_HOLDOUT_DIR` at a directory that does not exist forces the skip; without the variable the test looks for the private directory in its default location and runs the holdout checks if it finds it. Someone without the private files gets the same 12 passed and 3 skipped.

Run without the override on the maintainer's machine, where the private directory is present [measured, rerun for this revision]: `15 passed`. The three holdout tests above run and pass there.

The 12 passing tests cover: dev counts per family and trigger polarity; schema enums and per-task `task_sha256`; unique task ids and unique normalized questions; `source_refs` resolving to chapter and section headings in the corpus; `source_sha256` equal to the hash of the corpus file; calibration ids being a dev, non-trigger subset with the stated composition; the threshold record being dev-only and consistent; every file hash in `manifest.json`; the dev set hash; the dataset module importing no network, subprocess or model libraries; and the public holdout manifest counts.

**6.2 Recompute file hashes**

```bash
sha256sum evals/datasets/eval001/corpus/syn-git-01.md evals/datasets/eval001/tasks.dev.json
```

[measured] output matches `manifest.json`: `50968ea4...f9a31` for `syn-git-01.md` and `2a2071ed...468ce4` for `tasks.dev.json`. Checking all 12 entries of `file_sha256` against the files with `hashlib` gave 12 files, 0 mismatches. (The `holdout_manifest.json` entry is among them; the manifest hash is `e11651224cb341aa63c231ec92eae580b4b0d52a1b2abf0080eb675fd8baa213`.)

**6.3 Recompute the dev set hash and the similarity statistics**

```python
import sys, json, itertools
sys.path.insert(0, ".")
from tools.evals import dataset as D
ds = "evals/datasets/eval001/"
t = json.load(open(ds + "tasks.dev.json"))["tasks"]
print(D.set_sha256(t))                       # dev_set_sha256
sims = [D.jaccard_3gram(a["question"], b["question"]) for a, b in itertools.combinations(t, 2)]
print(len(sims), max(sims), sum(s >= 0.35 for s in sims))
```

[measured] `dev_set_sha256 = 71327cc5b7873280a77dc01c1e0cf6904acf0a1a274a65d5495176952ec68234` (equal to `manifest.json`), 4950 pairs, maximum 0.3333, 0 pairs at or above 0.35, 256 non-zero pairs, mean 0.0034, p95 0.0278, p99 0.0714. The 12 paraphrase similarities recomputed from `calibration_pairs.json` equal the stored values; range 0.0 to 0.2069, 0 at or above 0.35.

`set_sha256` hashes the task array sorted by `task_id` in canonical JSON (sorted keys, compact separators, `ensure_ascii=False`). `record_sha256` hashes one task without its own `task_sha256` field.

**6.4 Holdout hashes**

A party holding the private files recomputes `holdout_set_sha256` with `D.set_sha256` on the holdout task array and the file hashes with `sha256sum`, then compares them with the values in section 4, or simply runs the full test file without overriding `EVAL001_HOLDOUT_DIR`. When this revision was prepared, the private directory was present locally and the holdout tests ran (section 6.1: `15 passed`). That run checks the hashes and counts, the holdout/dev independence rules 1 to 4 and the absence of holdout strings from tracked files. It does not verify rules 5 and 6 or the authorship independence stated in section 4, and it does not verify the holdout content beyond what those tests check.

**6.5 Repository gates**

Run on the branch `docs/eval001-methodology-385` (base `9f2753c`, this document included). Captured output:

```text
$ ruff check .
All checks passed!

$ pytest -q
1234 passed, 26 skipped, 19 subtests passed in 5.86s
```

The 26 skips are in other test modules (`pytest -q -rs` lists none from `tests/evals/test_eval001_dataset.py`); the EVAL-001 tests all run, as section 6.1 shows.

## 7. Limitations and threats to validity

1. **Synthetic corpus [measured size, hypothesis on consequences].** 6 documents, 1185 words in total. Results on it will not generalize to real books or technical manuals [hypothesis]; real-domain replication is a separate plan item (PD-08). The documents are short enough that a model could hold all of them in context, which weakens any experiment about progressive disclosure on this corpus alone [hypothesis].
2. **Few documents, many tasks per section.** 100 dev tasks over 36 sections. Tasks on the same section are not independent, so the effective sample size is smaller than 100 [estimate]. Authors of both corpus and tasks are the same, so wording in questions may echo the source text; the similarity gate measures dev-holdout overlap, not question-to-source overlap [measured: gate is defined only between tasks].
3. **Small samples.** One task is 1 percentage point of the dev set and 5 percentage points of the holdout (1/100 and 1/20) [estimate]. Any future result should be published with sample size and uncertainty, not as a bare percentage.
4. **No human validation.** All 100 dev tasks are `draft` with `validated_by = null`. Gold strings and rubrics may contain errors [measured status; hypothesis on errors].
5. **Deterministic versus semantic rubrics.** `facts` and `no_fabrication` are typed `deterministic_or_semantic`. A normalized substring match can fail correct paraphrases (false fails) and accept a string without its meaning (false passes). A semantic judge would need calibration against human labels, which does not exist yet. `evidence` depends on the harness exposing citations and may be `unknown`.
6. **Generic abstention is not penalized by the rubric as written [measured on the six `abstain` tasks].** Those tasks have an empty `must_contain` (so `facts` is vacuous), a single short substring in `must_not_contain` (for example one fragment per task), and no `outcome` criterion. An answer that refuses or says "not stated" to everything, or that is simply vague, can pass them as long as it avoids that one substring. The mitigation is partial: the 20 answerable `grounding` tasks require specific `must_contain` strings, so blanket abstention fails those. A before-run decision is needed on whether to add an `outcome` criterion to `abstain` tasks and how an abstention is detected.
7. **No scorer yet.** The mapping from model output to outcome, and the string-matching routine, are unspecified in code. Two implementations could give different pass rates [hypothesis].
8. **Trigger tasks are single-criterion** and have no gold strings; they test a binary decision only, with 8 positives and 8 negatives. Precision and recall on 8 per class are very coarse [estimate].
9. **Similarity gate is lexical.** Section 5: paraphrase leakage is not detected. Holdout independence beyond lexical overlap rests on exclusive source documents and disjoint gold strings, which are verifiable only with the private files.
10. **Holdout verifiability.** Holdout content is private by design, so third parties can check counts and hash format but not content. Whoever runs the holdout must record the hash before the run.
11. **Fictitious-name memorization [hypothesis].** Invented names in the corpus may later appear in training data once the corpus is public (this repository is public). The dev set should be treated as exposed; only the private holdout is protected, and only as long as it stays private.

## 8. Evaluation protocol (not executed)

This protocol is a proposal. It is the offline-prepared design from the issue #374 specification and the research ledger. No part of it has been run.

1. **Pre-registration before any live run.** Record the experimental conditions, dataset version and hashes, model and harness, repetitions, `max_calls`, `max_input_tokens`, `max_output_tokens`, `max_cost_usd`, measurement method and stop condition. A live run needs explicit maintainer approval of the budget (see `AGENTS.md`, section "Evaluation-work cost discipline"). The research plan's candidate conditions are no skill, full document in context, RAG, Skill Creator output, book-to-skill output, and an optimized variant (the last only once it exists).
2. **Dry run first.** Offline dry-runs with no model exercise the runner and manifests. They do not demonstrate quality.
3. **Dev before holdout.** Use dev tasks (`split = dev`) for choosing prompts, rubric wording and harness settings. Freeze them, record the commit, then run the holdout once. Holdout runs carry the holdout hash in their config hashes.
4. **Scoring.** A task is pass or fail by `pass_rule = all_criteria`. A family metric is the proportion of tasks that pass; not an average grade. Trigger tasks yield precision and recall from `trigger`/`no_trigger`. Criteria that a harness cannot observe are `unknown`, not guessed, and are reported separately.
5. **Human calibration before publishing semantic-rubric numbers.** Sample tasks (the 16 in `calibration_ids.json` are the candidate), have a human label them, compare with the automatic rubric, and publish agreement. This has not been done.
6. **Report.** Sample size per family, which criteria were `unknown`, which tasks changed after validation, and the dataset version and hashes. Do not report an aggregate that mixes dev and holdout.
7. **Claims.** Statements about quality, routing or cost require the repository's reproducible-evidence gate (`AGENTS.md`, "Measure, do not assert"). A result on this synthetic dataset supports a claim about this dataset only.

## 9. Manifests, hashes and versioning

- Task schema `pd-dataset/v1`; manifest schema `pd-dataset-manifest/v1`; dataset version `1.0.0`, status `draft` [measured].
- `manifest.json` records counts (total, by family, by polarity, trigger polarity), `dev_set_sha256`, a SHA-256 per file (6 corpus documents, `tasks.dev.json`, `calibration_ids.json`, `calibration_pairs.json`, `similarity_distribution.json`, `threshold_calibration.json`, `holdout_manifest.json`), the similarity method and threshold, and a pointer to the private holdout.
- Each task has `task_sha256` (hash of its canonical JSON without that field) and `provenance.source_sha256` (hash of its corpus file), both recomputed by tests.
- The dataset is immutable by convention: changing a task, a corpus document or a threshold changes a hash, and should come with a new `dataset_version`, a refreshed manifest and an issue. The holdout in particular is never edited in place. The commit history of `evals/datasets/eval001/` shows one such refresh of the hashes (`ce615ba`).
- Enums in `tools/evals/dataset.py`: families `rules`, `grounding`, `trigger`, `multi_section`; outcomes `answer`, `abstain`, `trigger`, `no_trigger`; origins `synthetic_original`, `public_domain_authorized`, `licensed_authorized`; statuses `draft`, `validated`. Only `validated` tasks are intended to enter a run, and only a human sets `validated_by`. No task is validated today.
- Never stored: raw copyrighted text, live trajectories, model outputs, private data.
