---
pretty_name: book-to-skill EVAL-001 (dev split, draft)
license: mit
language:
- pt
task_categories:
- question-answering
tags:
- agent-skills
- evaluation
- synthetic
size_categories:
- n<1K
---

# book-to-skill EVAL-001 — dev split (100 tasks, draft)

## Status

**Draft. Not validated.** Every task has `status = draft` and `validated_by = null`. No model has been evaluated on this dataset. No scorer applies the rubrics to a model answer: the repository has a scorer for recorded trajectories (`tools/evals/score.py`), but no code maps a free-text answer to `answer`, `abstain`, `trigger` or `no_trigger`. The `facts` and `evidence` criteria have no implemented judge. Nothing here is a benchmark result.

## What is public here

- **100 dev tasks** (`tasks.dev.json`), schema `pd-dataset/v1`. Families: `rules` 42, `grounding` 26, `multi_section` 16, `trigger` 16.
- **Corpus:** six original synthetic Brazilian Portuguese documents about fictitious organizations and services (`corpus/`). No book, standard or third-party documentation was copied.
- **Holdout: counts and hashes only.** 20 holdout tasks exist in a private location and are not published. The public `holdout_manifest.json` gives the counts and the SHA-256 of the holdout set. Holdout content is not in this card or in the repository.

## Split

| Split | Tasks | Where | Public content |
|---|---|---|---|
| dev | 100 | `tasks.dev.json` in the repository | Yes: questions, gold strings, rubrics, answer keys |
| holdout | 20 | private, not in git | No: only counts (`grounding` 5, `multi_section` 3, `rules` 8, `trigger` 4) and hashes |

Do not read the holdout split as validated. Its tasks have not been run and cannot be run without the private files.

## Known limits

- **No behavioural validation.** No model result, accuracy, token or cost figure exists for these tasks.
- **Rubrics are a specification.** `facts` is a normalized string match in the deterministic reading; a semantic reading needs human calibration. No human calibration result exists.
- **Similarity gate does not detect paraphrase.** The dev-holdout check uses 3-gram Jaccard at 0.35. Paraphrase pairs scored 0.0 to 0.2069 and none was flagged.
- **Small corpus.** 36 sections; about 3.2 task references per section, so questions share sections.
- Authorship independence of the holdout is procedural, not verified by code.

## Reproduce the integrity checks

```bash
EVAL001_HOLDOUT_DIR=/nonexistent python -m pytest -q tests/evals/test_eval001_dataset.py -rs
```

Result on the public tree: `12 passed, 3 skipped` (the 3 skipped need the private holdout). Method and hashes: `docs/eval001-methodology.md`.

## Intended use

Inputs for later pre-registered experiments. Not for ranking models or claiming a skill improves answers.

## License and attribution

- Dataset license: MIT (`license: mit` above).
- Records keep their original per-record license field, `project-mit-synthetic`. That value is not edited in the published records.
- Attribution: book-to-skill project, https://github.com/virgiliojr94/book-to-skill.
- The corpus is original synthetic text. No book, standard or third-party documentation is included.
