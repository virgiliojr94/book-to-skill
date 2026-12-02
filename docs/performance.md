---
description: "Token cost of book-to-skill: the Discovery Loop Tax (source tokens measured, book-to-skill side assumed), the estimated generation cost, and what is measured vs estimated."
seo_title: "Performance & Token Cost - book-to-skill Benchmarks"
---

# Performance & Cost

Not every number below has the same standing. Each section is labelled:

- **MEASURED**: source and extraction token counts (`tiktoken`, cl100k_base) and
  extraction timings. Reproducible with the commands shown, given the same book.
- **ESTIMATE**: the book-to-skill column (~5,000 tokens is an assumption: a ~4K
  resident core plus a ~1K chapter, not a per-query measurement) and the generation
  cost (~\$1 per book; output size and price are assumed, not measured).
- **HYPOTHESIS**: the discovery-loop column, a model driven by chapter sizes
  (`tools/discovery_tax.py`), not observed agent traces.
- **NOT VERIFIED**: rows whose input is not published (marked below).

Answer accuracy of generated skills is not measured here.

## Extraction (real conversions)

**MEASURED** with `pdftotext` (PDF) and `ebooklib` (EPUB):

| Book | Format | Pages | Tokens | Chapters auto-detected |
|------|--------|------:|-------:|-----------------------:|
| Think Python 2 | PDF | 244 | 119K | 19 |
| Working Backwards | PDF | 371 | 175K | 10 |
| Pro Git | PDF | 501 | 229K | — † |
| Moby-Dick | EPUB | — | 301K | 133 |

† Pro Git heads chapters with section titles (no `Chapter N`), so it does not
auto-segment. Moby-Dick's bodies use bare titles, but its Roman-numeral table of
contents is detected (133). No limitations page exists yet; this note is the only record.

**Extraction method matters for technical books.** On a 103-page technical PDF:

| Method | Time | Tables | Code blocks |
|--------|-----:|-------:|------------:|
| pdftotext | 0.1s | 0 | 0 |
| Docling (technical mode) | 164s | 48 | 36 |

pdftotext is instant but flattens structure; Docling is ~1.5s/page but preserves
tables and code as markdown. Pick text mode for prose, technical mode for code/tables.

## The Discovery Loop Tax

Tokens entering context to answer **one** targeted question. The **context-dump**
column is MEASURED (`tiktoken` count of the full text). The **book-to-skill** column
is an ESTIMATE: it assumes a resident core (~4K, `--core-tokens 4000` default in
`tools/discovery_tax.py`) plus one compiled chapter (~1K) ≈ **5,000 tokens**; it was
not measured per query. The **discovery-loop** column is a HYPOTHESIS (a model, not
observed traces).

| Book (chapter size) | Context-dump | Discovery loop | book-to-skill | vs dump / loop |
|---------------------|-------------:|---------------:|--------------:|:--------------:|
| Think Python 2 (small) | 119,264 | 12,152 | ~5,000 | 24× / 2.4× |
| Working Backwards (medium) | 175,253 | 33,444 | ~5,000 | 35× / 6.7× |
| AI Engineering (large) ‡ | 256,287 | 77,866 | ~5,000 | 51× / 15.6× |

```bash
python3 tools/discovery_tax.py --full-text /tmp/book_skill_work/full_text.txt --target-chapter 5
```

‡ **NOT VERIFIED**: the AI Engineering input text is not published and the Extraction
table has no count for it, so the 256,287 / 51× row cannot be reproduced from this
repository. The headline range therefore uses only the two rows with published
extraction counts (24×–35×).

- The **context-dump** advantage (24–35× on the two rows that have counts in the
  Extraction table; the ratio is dump tokens / ~5,000) is the strongest claim: the
  dump cost recurs on *every conversation turn*. The denominator is the assumption
  above, and the dump counts for those two books are not reproducible from this
  repository (the source texts are not published).
- The **discovery-loop** advantage (2.4–6.7× on those rows) is a one-time cost and a
  model using the book's real ToC/chapter sizes; it scales with chapter size.
  HYPOTHESIS.

## Generation cost

**ESTIMATE.** One-pass full conversion. The Input column does not match the
Extraction table (each value is ~1.3× the extraction count, e.g. 155K vs 119K for
Think Python 2) and its origin is not documented here, so it is not labelled measured.
Output size is assumed, not measured; price is the list price assumed here (Claude
Sonnet 4.5, \$3 / \$15 per MTok input/output), not re-checked:

| Book | Input | Output | ~Cost |
|------|------:|-------:|------:|
| Think Python 2 | 155K | 28K | \$0.88 |
| Working Backwards | 228K | 19K | \$0.96 |
| Pro Git | 298K | 23K | \$1.23 |
| Moby-Dick | 391K | 17K | \$1.42 |

Roughly **\$1 per book** for a full skill (estimate) — paid once. Re-reading the same PDF into
context every session costs far more over time (see the Discovery Loop Tax above).

## Generated-skill output quality

A before/after of the adaptive-depth change (`v1.0.0`, #20) on one chapter:

| Artifact | Old spec | New spec |
|----------|---------:|---------:|
| Chapter file (tokens) | 473 | 1,219 |
| Worked example present | no | yes |
| Cheatsheet decision rules | 0 | 32 |
| Cheatsheet keyword/definition lines | 9 | 0 |

The new spec turns the cheatsheet from a glossary into a decision layer and gives
study-depth chapters a reproduced worked example.

**NOT VERIFIED** as to method: the table above is a single-chapter before/after; the
token counts are reported as-is and are not reproducible from this repository.
