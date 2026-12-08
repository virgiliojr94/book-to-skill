# What book-to-skill claims, and what it does not

## The problem

Tools that turn documents into AI context tend to publish numbers without saying how they were obtained. A reader cannot tell a measured result from an assumption, so every number becomes a matter of trust.

## What book-to-skill is

book-to-skill turns books and documents into structured, on-demand Agent Skills that any agent supporting the open Agent Skills format can load: GitHub Copilot CLI, Amp, Claude Code, Codex, Hermes Agent, OpenCode and OpenClaw. A Python extractor reads the document ([AGENTS.md:9](https://github.com/virgiliojr94/book-to-skill/blob/951113238f7d3181ab5c8e484504516f13ed6016/AGENTS.md#L9)); an agent following the skill instructions writes the chapters, which the host loads only when a question needs them.

## Why a claims ledger

Each public claim below carries one label: **measured** (with the source), **verified by code inspection** (with the line), **estimate** (with the assumption), or **not claimed**. All references point to commit `9511132`, so they do not move when the repository changes.

| Claim | Label | Evidence |
|---|---|---|
| The test suite passes | Measured: 1,247 passed, 26 skipped, on a clean checkout of `9511132` | `pytest -q` ([CONTRIBUTING.md:32](https://github.com/virgiliojr94/book-to-skill/blob/951113238f7d3181ab5c8e484504516f13ed6016/CONTRIBUTING.md#L32)) |
| The extractor is deterministic | Design intent, not a measured property | [AGENTS.md:9](https://github.com/virgiliojr94/book-to-skill/blob/951113238f7d3181ab5c8e484504516f13ed6016/AGENTS.md#L9) |
| A skill-based query uses fewer tokens than dumping the whole book | Estimate | [docs/performance.md:49-53](https://github.com/virgiliojr94/book-to-skill/blob/951113238f7d3181ab5c8e484504516f13ed6016/docs/performance.md#L49-L53), [README.md:110](https://github.com/virgiliojr94/book-to-skill/blob/951113238f7d3181ab5c8e484504516f13ed6016/README.md#L110) |
| The 24× and 35× ratios | Estimate: measured dump count divided by an assumed ~5,000 tokens | [docs/performance.md:57-58](https://github.com/virgiliojr94/book-to-skill/blob/951113238f7d3181ab5c8e484504516f13ed6016/docs/performance.md#L57-L58) |
| A full skill costs about $1 per book to generate | Estimate: output size and price assumed | [docs/performance.md:75-88](https://github.com/virgiliojr94/book-to-skill/blob/951113238f7d3181ab5c8e484504516f13ed6016/docs/performance.md#L75-L88) |
| The grounding check is lexical | Verified by code inspection | [tools/ground_check.py:174](https://github.com/virgiliojr94/book-to-skill/blob/951113238f7d3181ab5c8e484504516f13ed6016/tools/ground_check.py#L174), [:186](https://github.com/virgiliojr94/book-to-skill/blob/951113238f7d3181ab5c8e484504516f13ed6016/tools/ground_check.py#L186) |
| The grounding check refuses symlinked inputs | Verified by code inspection | [tools/ground_check.py:204-216](https://github.com/virgiliojr94/book-to-skill/blob/951113238f7d3181ab5c8e484504516f13ed6016/tools/ground_check.py#L204-L216) |
| Answer accuracy of generated skills | Not claimed: not measured | [docs/performance.md:19](https://github.com/virgiliojr94/book-to-skill/blob/951113238f7d3181ab5c8e484504516f13ed6016/docs/performance.md#L19), [README.md:56](https://github.com/virgiliojr94/book-to-skill/blob/951113238f7d3181ab5c8e484504516f13ed6016/README.md#L56) |
| A live model benchmark result | Not claimed: none is in the repository | [AGENTS.md:104-109](https://github.com/virgiliojr94/book-to-skill/blob/951113238f7d3181ab5c8e484504516f13ed6016/AGENTS.md#L104-L109) |

## Why this is useful

A team deciding whether to adopt the tool can see which numbers to rely on and which to re-measure on their own documents. A contributor can see what a new claim must carry before it reaches the README.

## Limitations

- No measured answer accuracy, and no measured token or dollar saving per task.
- No zero-hallucination claim. The grounding check does not judge meaning (see the fidelity gate article).
- The cost estimate uses a list price that has not been re-checked.

## How to read any number from this project

1. Check its label ([docs/performance.md:8-17](https://github.com/virgiliojr94/book-to-skill/blob/951113238f7d3181ab5c8e484504516f13ed6016/docs/performance.md#L8-L17)).
2. For a ratio, check the assumption in the denominator.
3. Check the commit it was taken at. A number from an older commit may not hold on the current one.
