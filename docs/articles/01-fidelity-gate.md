# A lexical fidelity gate for generated skills

## The problem

When an agent writes a skill from a book, it can bring in material the book does not contain: a case study from elsewhere, a misattributed framework, a wrong count. Nothing in the generated text marks that material as invented.

## The solution: Step 9.5b

For local-file conversions, the generator runs a grounding check before a skill is reported as done ([GENERATION.md:225-232](https://github.com/virgiliojr94/book-to-skill/blob/951113238f7d3181ab5c8e484504516f13ed6016/GENERATION.md#L225-L232)). While writing chapters, the generator records a `grounding.json` beside the extracted text: each chapter's line span and, for each specific claim, the terms it asserts ([GENERATION.md:101](https://github.com/virgiliojr94/book-to-skill/blob/951113238f7d3181ab5c8e484504516f13ed6016/GENERATION.md#L101)). Search & Read (Mode 2) skips the check because it does not store the source text, and records this under `Scope & Limits`. For local files:

```text
python3 tools/ground_check.py SKILL_DIR --source full_text.txt --grounding grounding.json
```

- The source is split into pages at form-feed characters ([tools/ground_check.py:275](https://github.com/virgiliojr94/book-to-skill/blob/951113238f7d3181ab5c8e484504516f13ed6016/tools/ground_check.py#L275)). A page is considered if its line range overlaps the chapter's line span ([:130](https://github.com/virgiliojr94/book-to-skill/blob/951113238f7d3181ab5c8e484504516f13ed6016/tools/ground_check.py#L130), [:172](https://github.com/virgiliojr94/book-to-skill/blob/951113238f7d3181ab5c8e484504516f13ed6016/tools/ground_check.py#L172)). A claim passes when at least one of its terms is a substring of the normalized text of any such page ([:174](https://github.com/virgiliojr94/book-to-skill/blob/951113238f7d3181ab5c8e484504516f13ed6016/tools/ground_check.py#L174), [:186](https://github.com/virgiliojr94/book-to-skill/blob/951113238f7d3181ab5c8e484504516f13ed6016/tools/ground_check.py#L186)). Normalization lowercases, collapses whitespace and undoes typographic apostrophes and line-wrap hyphenation ([:79](https://github.com/virgiliojr94/book-to-skill/blob/951113238f7d3181ab5c8e484504516f13ed6016/tools/ground_check.py#L79)).
- The match is against the whole page, not only the chapter's own lines. If a chapter ends mid-page, text on the rest of that page counts as support for it.
- If the terms occur only in another chapter, it reports `WRONG_CHAPTER` ([:192](https://github.com/virgiliojr94/book-to-skill/blob/951113238f7d3181ab5c8e484504516f13ed6016/tools/ground_check.py#L192)). If they occur nowhere in the expected span, it reports `UNFOUND` ([:197](https://github.com/virgiliojr94/book-to-skill/blob/951113238f7d3181ab5c8e484504516f13ed6016/tools/ground_check.py#L197)).
- Exit codes: 0 grounded, 1 findings, 2 bad input ([:34](https://github.com/virgiliojr94/book-to-skill/blob/951113238f7d3181ab5c8e484504516f13ed6016/tools/ground_check.py#L34)). Symlinked inputs are refused with exit 2 ([:204-216](https://github.com/virgiliojr94/book-to-skill/blob/951113238f7d3181ab5c8e484504516f13ed6016/tools/ground_check.py#L204-L216)).
- The generator must fix findings against the source text and must not edit `grounding.json` to hide them ([GENERATION.md:232](https://github.com/virgiliojr94/book-to-skill/blob/951113238f7d3181ab5c8e484504516f13ed6016/GENERATION.md#L232)).

## Evidence

A synthetic source and five single-claim manifests, run at commit `9511132`. No model was called. The fixture is original text, not book text.

`full_text.txt` (6 lines; `^L` marks a form-feed page break, at the start of line 5):

```text
1  Chapter 1 Timeouts
2  Clients must set a timeout on every request.
3  Chapter 2 Retries
4  Retries must use exponential backoff.
5  ^LChapter 3 Limits
6  Servers must cap concurrent connections.
```

Chapter spans: 1 = lines 1-2, 2 = lines 3-4, 3 = lines 5-6. Page 1 is lines 1-4, page 2 is lines 5-6. Each case is one claim in `cases/<name>.json`; the command is:

```text
python3 tools/ground_check.py skill --source full_text.txt --grounding cases/<name>.json
```

| Case | Declared chapter | Claim (terms) | Result |
|---|---|---|---|
| A positive control | 2 | "Retries use exponential backoff" (`exponential backoff`) | exit 0 |
| B negative control | 2 | "Retries use a circuit breaker" (`circuit breaker`) | exit 1, `UNFOUND` |
| C negation | 2 | "Retries must NOT use exponential backoff" (`exponential backoff`) | exit 0 |
| D same page, outside the span | 1 | "Timeouts require exponential backoff" (`exponential backoff`) | exit 0 |
| E different page | 3 | "Limits require exponential backoff" (`exponential backoff`) | exit 1, `WRONG_CHAPTER` (found in chapters 1, 2) |

Raw output of the five runs:

```text
A-positive: exit 0
    Grounding check passed: claims land in their chapters and counts match their lists.
B-negative: exit 1
      ERROR grounding.json UNFOUND c1: chapter 2 text contains none of the claimed terms (circuit breaker) - Retries use a circuit breaker
C-negation: exit 0
    Grounding check passed: claims land in their chapters and counts match their lists.
D-same-page: exit 0
    Grounding check passed: claims land in their chapters and counts match their lists.
E-other-page: exit 1
      ERROR grounding.json WRONG_CHAPTER c1: expected chapter 3 but terms occur only in chapter(s) 1, 2: Limits require exponential backoff
```

(Each failing run also prints a one-line summary; omitted here.)

What each case shows, and no more:

- **A and B:** in this fixture, a claim whose term is present passes and a claim whose term is absent is reported.
- **C:** the check does not read negation. The claim says the opposite of the source and passes because the term is present.
- **D:** chapter 1 ends at line 2, but the term sits on line 4, on the same page. The claim passes. Matching is page-granular, so a page break is the finest boundary the check enforces.
- **E:** the term is absent from the page that overlaps chapter 3, so the claim fails. Because it occurs in chapters 1 and 2, the report is `WRONG_CHAPTER` rather than `UNFOUND`.

Reproduce: the fixture files and a `run.sh` that runs the five cases are kept with the article (`full_text.txt`, `cases/*.json`, `skill/SKILL.md.fixture`, `output.txt`). Check out `9511132` and pass its path to `run.sh`. The fixture is stored as `SKILL.md.fixture` so a checkout does not expose it as an installed skill; `run.sh` copies it to a temporary directory as `SKILL.md`. These five cases show how the check behaves on this fixture. They do not measure how often it catches fabrications in real generated skills.

## Why this is useful

For a claim whose recorded terms never appear in its chapter's pages, the gate reports it, cheaply and offline, before a skill is published (case B). It is part of the documented generation flow, not an optional add-on. How much of real fabrication that covers has not been measured.

## Limitations

- **It is lexical, not semantic.** One matching term is enough to pass. A claim that reverses the source's meaning passes when it reuses the source's words (case C).
- **It is page-granular.** A term found elsewhere on a page that overlaps the chapter span counts as support (case D).
- A correct paraphrase with no matching term can fail.
- Claims and terms are recorded by the same agent that writes the skill. A claim that is never recorded is never checked.
- No rejection rate on real generated skills is published yet.

A skill whose correctness matters still needs human review. The gate narrows what that review must catch; it does not replace it.
