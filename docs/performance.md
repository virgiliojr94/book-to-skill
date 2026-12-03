---
description: "Token-cost tables for book-to-skill: what is measured, what is estimated and what is not verified, with the command to reproduce each row."
seo_title: "Performance & Token Cost - book-to-skill Benchmarks"
---

# Performance & Cost

The numbers below are not all of one kind, so every table carries a label:

| Label | Meaning |
|---|---|
| **MEASURED** | Produced by a command in this repo against a real file; reproducible. |
| **ESTIMATE** | Derived from measured numbers by a stated calculation, not observed. |
| **HYPOTHESIS** | Output of a model of agent behaviour, not an observation of one. |
| **NOT VERIFIED** | The input is not published here, so the row cannot be reproduced. |

Token counts use `tiktoken` (cl100k_base); the discovery model is
`tools/discovery_tax.py`.

## Extraction (real conversions) — MEASURED

Measured with `pdftotext` (PDF) and `ebooklib` (EPUB):

| Book | Format | Pages | Tokens | Chapters auto-detected |
|------|--------|------:|-------:|-----------------------:|
| Think Python 2 | PDF | 244 | 119K | 19 |
| Working Backwards | PDF | 371 | 175K | 10 |
| Pro Git | PDF | 501 | 229K | — † |
| Moby-Dick | EPUB | — | 301K | 133 |

† Pro Git heads chapters with section titles (no `Chapter N`), so it does not
auto-segment. Moby-Dick's bodies use bare titles, but its Roman-numeral table of
contents is detected (133).

**Extraction method matters for technical books.** On a 103-page technical PDF —
MEASURED:

| Method | Time | Tables | Code blocks |
|--------|-----:|-------:|------------:|
| pdftotext | 0.1s | 0 | 0 |
| Docling (technical mode) | 164s | 48 | 36 |

pdftotext is instant but flattens structure; Docling is ~1.5s/page but preserves
tables and code as markdown. Pick text mode for prose, technical mode for code/tables.

## The Discovery Loop Tax

Tokens entering context to answer **one** targeted question.

| Book (chapter size) | Context-dump | Discovery loop | book-to-skill | vs dump / loop | Row status |
|---------------------|-------------:|---------------:|--------------:|:--------------:|:-----------|
| Think Python 2 (small) | 119,264 | 12,152 | ~5,000 | 24× / 2.4× | reproducible |
| Working Backwards (medium) | 175,253 | 33,444 | ~5,000 | 35× / 6.7× | reproducible |
| AI Engineering (large) | 256,287 | 77,866 | ~5,000 | 51× / 15.6× | **NOT VERIFIED** |

How to read each column:

- **Context-dump** is MEASURED with `tiktoken` over the extracted text.
- **book-to-skill** is an ESTIMATE, not a measurement: a resident core (~4K) plus
  one compiled chapter (~1K) ≈ 5,000 tokens. It is the same assumed figure in
  every row, so every ratio in the table inherits that assumption.
- **Discovery loop** is a HYPOTHESIS — the output of `tools/discovery_tax.py`
  modelling an agent that re-fetches the ToC and backtracks on each turn, not an
  observed transcript.
- The **AI Engineering** row is **NOT VERIFIED**: its 256,287-token input is not
  published in this repository, so the row cannot be reproduced here.

```bash
python3 tools/discovery_tax.py --full-text /tmp/book_skill_work/full_text.txt --target-chapter 5
```

The defensible range is therefore **24×–35× against a context dump**, from the two
reproducible rows, with the book-to-skill side assumed rather than measured. The
discovery-loop advantage on those rows (2.4×–6.7×) is a one-time cost and scales
with chapter size.

## Generation cost — ESTIMATE

One-pass full conversion, priced from token counts (Claude Sonnet 4.5,
\$3 / \$15 per MTok input/output):

| Book | Input | Output | ~Cost |
|------|------:|-------:|------:|
| Think Python 2 | 155K | 28K | \$0.88 |
| Working Backwards | 228K | 19K | \$0.96 |
| Pro Git | 298K | 23K | \$1.23 |
| Moby-Dick | 391K | 17K | \$1.42 |

The **Input** column does not match the extraction table above: it is uniformly
1.30× the measured extracted tokens for all four books, so it was scaled rather
than measured, and the scaling factor is not documented here. Read the costs as
order-of-magnitude only — roughly **\$1 per book**, paid once.

## Generated-skill output quality — MEASURED, one chapter

A before/after of the adaptive-depth change (`v1.0.0`, #20) on a single chapter:

| Artifact | Old spec | New spec |
|----------|---------:|---------:|
| Chapter file (tokens) | 473 | 1,219 |
| Worked example present | no | yes |
| Cheatsheet decision rules | 0 | 32 |
| Cheatsheet keyword/definition lines | 9 | 0 |

The new spec turns the cheatsheet from a glossary into a decision layer and gives
study-depth chapters a reproduced worked example. This is one chapter of one book,
not a sample.

## Answer accuracy — NOT VERIFIED

Nothing in this repository measures whether a generated skill yields *correct*
answers. There is no accuracy benchmark, no graded question set and no measured
hallucination rate. What extraction gives you is provenance — chapter text comes
from the file you supplied — not a guarantee that an agent reading it answers
correctly.
