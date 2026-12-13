# Token cost: what is measured and what is assumed

## The problem

"Saves N× tokens" is a common claim for context tools, and it is rarely clear whether N was measured per task or derived from an assumption. The two lead to very different decisions.

## What book-to-skill does

Instead of pasting a whole book into context on every turn, an agent with a book-to-skill skill keeps a small core resident and loads one chapter when a question needs it. The structuring cost is paid once, at conversion ([README.md:110](https://github.com/virgiliojr94/book-to-skill/blob/951113238f7d3181ab5c8e484504516f13ed6016/README.md#L110)).

## The evidence, split by standing

**Measured.** Token counts of the full extracted text, counted with `tiktoken` (cl100k_base) ([docs/performance.md:10-11](https://github.com/virgiliojr94/book-to-skill/blob/951113238f7d3181ab5c8e484504516f13ed6016/docs/performance.md#L10-L11)): 119,264 tokens for *Think Python 2* and 175,253 for *Working Backwards* ([:57-58](https://github.com/virgiliojr94/book-to-skill/blob/951113238f7d3181ab5c8e484504516f13ed6016/docs/performance.md#L57-L58)). The source texts are not published, so these counts cannot be reproduced from the repository ([:64-68](https://github.com/virgiliojr94/book-to-skill/blob/951113238f7d3181ab5c8e484504516f13ed6016/docs/performance.md#L64-L68)).

**Assumed.** The skill side is about 5,000 tokens: a ~4,000-token resident core (the `--core-tokens` default, [tools/discovery_tax.py:118](https://github.com/virgiliojr94/book-to-skill/blob/951113238f7d3181ab5c8e484504516f13ed6016/tools/discovery_tax.py#L118)) plus a ~1,000-token chapter. It was not measured per query ([docs/performance.md:49-53](https://github.com/virgiliojr94/book-to-skill/blob/951113238f7d3181ab5c8e484504516f13ed6016/docs/performance.md#L49-L53)).

**Result.** Dividing the measured dump count by the assumed 5,000 gives about 24× and 35×. Because the denominator is assumed, both ratios are **estimates**, not measured savings ([:57-58](https://github.com/virgiliojr94/book-to-skill/blob/951113238f7d3181ab5c8e484504516f13ed6016/docs/performance.md#L57-L58), [:64-68](https://github.com/virgiliojr94/book-to-skill/blob/951113238f7d3181ab5c8e484504516f13ed6016/docs/performance.md#L64-L68)).

**Generation cost.** About $1 per book, also an estimate: output size and price are assumed and the price was not re-checked ([:75-88](https://github.com/virgiliojr94/book-to-skill/blob/951113238f7d3181ab5c8e484504516f13ed6016/docs/performance.md#L75-L88)).

## Why this is still useful

The dump side is measured as a size: a whole book is 100,000+ tokens of context. What that size costs per turn is not measured here, and it depends on the harness. A harness may cache a repeated prompt prefix, compact earlier turns, or otherwise manage context, so the recurring cost of a dump can be well below "book size × number of turns". This article does not measure any of those effects, and the 24× and 35× ratios compare sizes, not billed cost.

What the ratios do show is the size difference between keeping a whole book resident and keeping a small core resident. The estimate is a reasonable basis for trying the tool, not for budgeting.

## Limitations

- The ratio compares context sizes. It does not model prompt caching, compaction or other context management in the harness, so it is not a billing prediction.
- The ratio says nothing about answer quality. Answer accuracy is not measured ([docs/performance.md:19](https://github.com/virgiliojr94/book-to-skill/blob/951113238f7d3181ab5c8e484504516f13ed6016/docs/performance.md#L19)).
- It does not count failed attempts or retries.
- It excludes the one-time generation cost.

## What would turn this into a measured claim

The same tasks run with and without the skill, tokens counted per call, failed attempts included, and a token and cost ceiling registered before the run ([AGENTS.md:104-109](https://github.com/virgiliojr94/book-to-skill/blob/951113238f7d3181ab5c8e484504516f13ed6016/AGENTS.md#L104-L109)). Until that run exists, use "estimate" next to every ratio, and never state a ratio without its assumption.
