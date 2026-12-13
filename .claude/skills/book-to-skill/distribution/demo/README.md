# Extraction Demo (DIST-002, synthetic, offline)

This is an **Extraction Demo**, not an end-to-end demo. It shows the first half of the conversion flow (input to extracted text and chapter detection) with a synthetic document. Original text, no book, no model call. Skill generation and skill use are not shown here (steps 4 and 5).

## What runs here

| Step | Status | Evidence |
|---|---|---|
| 1. Input: `input/backpressure.md` (synthetic, 3 chapters) | Runs | `sha256` a1c5ba6c5760a231 |
| 2. Extraction: `python3 -m book_to_skill <input> --install-missing no` with `BOOK_SKILL_WORKDIR` set | Runs offline | `expected-extraction-full_text.txt` (sha256 95d65333c74b697b), `expected-metadata.json` |
| 3. Chapter detection | Runs | `chapters_detected: 3`, titles in `expected-metadata.json` |
| 4. Skill generation (`SKILL.md`, per-chapter summaries, Step 7+) | **Blocked** (generation step; not run) | Done by the host agent following `SKILL.md`. Needs a live model call. Live budget is zero and PD-04 is suspended. Not simulated. |
| 5. Use of the skill (agent loads a chapter and answers) | **Blocked** | Depends on step 4. |

## Reproduce steps 1–3

```bash
export HOME="$(mktemp -d)"            # isolates ~/.agents and ~/.claude writes
export BOOK_SKILL_WORKDIR="$(mktemp -d)"
python3 -m book_to_skill distribution/demo/input/backpressure.md --install-missing no
diff <(sed 2d "$BOOK_SKILL_WORKDIR/full_text.txt") <(sed 2d distribution/demo/expected-extraction-full_text.txt)
```

Expected: `diff` prints nothing. Line 2 is skipped on purpose: it records the absolute input path, which differs per checkout. Run from the repository root. Do not use `python3 -I`, which hides the checkout from the import path.

## Limits

- Shows extraction and chapter detection only. It does not show that a generated skill is correct.
- The input has three chapters and about 60 words, so the chapter detection shown here says nothing about real books.
- Not a demonstration of answer quality. Answer accuracy is not measured (`docs/performance.md`).
