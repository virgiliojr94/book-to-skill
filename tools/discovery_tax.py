#!/usr/bin/env python3
"""
discovery_tax.py — measure the "Discovery Loop Tax".

Quantifies, on a *real* extracted book, how many tokens three strategies put
into an agent's context to answer one targeted question:

  1. context-dump   — the whole book stays resident, re-billed every turn
  2. discovery-loop — a live PDF-reading agent navigates: reads the ToC, then
                      pulls raw chapters until it locates the answer (and, per
                      Kyle Parratt's critique, backtracks for missing
                      definitions). These fetched pages land in history.
  3. book-to-skill  — a small resident SKILL.md core + one pre-compiled chapter
                      loaded on demand.

Honesty notes:
  * Token counts use tiktoken (cl100k_base) when installed, else the
    extractor's estimate_tokens() (words/0.75, CJK characters counted
    directly). The method used is printed in the report.
  * The discovery-loop figure is a *model* with stated assumptions, not a
    measurement of a specific agent. It uses the REAL token sizes of the
    book's ToC and chapters, so it is a defensible estimate, not a guess.
  * It reports a best case (ToC + target chapter only) and a loop case
    (ToC + target chapter + one prior chapter for a missing definition).

Usage:
  python3 tools/discovery_tax.py --full-text <full_text.txt> \
      [--skill-dir <skill_folder>] [--target-chapter N] [--core-tokens 4000]
"""

from __future__ import annotations

import argparse
import json
import re
import sys

# Keep a deployed skill directory clean: importing the package below would
# otherwise write __pycache__/*.pyc beside the sources, leaving build artifacts
# inside the skill. `__name__` is bound before the module body runs, so this
# holds for a direct invocation and never mutates an embedding process that
# merely imports this module. Must be set BEFORE `book_to_skill` is imported.
if __name__ == "__main__":
    sys.dont_write_bytecode = True
from pathlib import Path

# Reuse the extractor's hardened chapter detection instead of duplicating it, so
# discovery_tax and the pipeline always agree on what a chapter is (Arabic +
# Roman headings, prose/cross-reference rejection, list-item rejection).
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
# Reuse the extractor's ToC detection too (multilingual + CJK), so discovery_tax
# and the pipeline agree on what a ToC is — the stale local regex here only
# matched EN/ES/PT and silently missed FR/DE/IT/NL/CJK books.
from book_to_skill.utils import (  # noqa: E402
    _chapter_number as chapter_number,
    _TOC_PATTERN as toc_pattern,
    # Reuse the extractor's estimate for the no-tiktoken fallback, so both tools
    # report the same number for the same text. A plain words/0.75 count
    # collapses space-less Chinese/Japanese paragraphs to one or two tokens; for
    # text without CJK characters estimate_tokens() is exactly words/0.75.
    estimate_tokens,
)
from book_to_skill.config import CJK_CHARS_PER_TOKEN, WORDS_PER_TOKEN  # noqa: E402
from tools.scan_generated_skill import (  # noqa: E402
    MAX_FILE_BYTES,
    MAX_SKILL_FILES,
    MAX_TOTAL_BYTES,
    _walk_markdown,
)
from tools.validate_skill import get_scalar, parse_frontmatter  # noqa: E402


BUDGETS = {
    "SKILL.md#body": {
        "source_line": 140,
        "kind": "limit",
        "operator": "<",
        "limit": 4000,
    },
    "glossary.md": {
        "source_line": 111,
        "kind": "limit",
        "operator": "≤",
        "limit": 1500,
    },
    "patterns.md": {
        "source_line": 117,
        "kind": "limit",
        "operator": "≤",
        "limit": 2000,
    },
    "cheatsheet.md": {
        "source_line": 134,
        "kind": "limit",
        "operator": "≤",
        "limit": 1200,
    },
    "SKILL.md#core-frameworks": {
        "source_line": 170,
        "kind": "target",
        "operator": "~",
        "target": 2000,
    },
}
CHAPTER_TARGETS = {
    ("text", "reference"): (800, 1200),
    ("text", "study"): (1000, 1800),
    ("technical", "reference"): (1200, 1800),
    ("technical", "study"): (2000, 3000),
}
TOKENIZER_METHOD = "tokenizer:tiktoken/cl100k_base (proxy for other host tokenizers)"


class BudgetReportError(ValueError):
    """The skill directory cannot produce a complete, bounded report."""


def classify_limit(tokens: int, budget: dict) -> str:
    within = (
        tokens < budget["limit"]
        if budget["operator"] == "<"
        else tokens <= budget["limit"]
    )
    return "within" if within else "over"


def _tokenizer_encoding():
    try:
        import tiktoken

        return tiktoken.get_encoding("cl100k_base")
    except Exception:
        return None


def _counts(text: str, encoding) -> list[dict]:
    return [
        {"method": "estimate:extractor", "tokens": estimate_tokens(text)},
        {"method": "estimate:chars/4", "tokens": len(text) // 4},
        {
            "method": TOKENIZER_METHOD,
            "tokens": len(encoding.encode(text)) if encoding is not None else None,
            "status": "available" if encoding is not None else "unavailable",
        },
    ]


def _diverges(counts: list[dict]) -> bool:
    extractor, chars = counts[0]["tokens"], counts[1]["tokens"]
    if not extractor or not chars:
        return extractor != chars
    return max(extractor, chars) > min(extractor, chars) * 1.5


def _row(
    path: str,
    text: str,
    role: str,
    encoding,
    budget: dict | None = None,
    status: str | None = None,
) -> dict:
    counts = _counts(text, encoding)
    if status is None and budget is not None:
        if budget["kind"] == "limit":
            status = classify_limit(counts[0]["tokens"], budget)
        elif "minimum" in budget:
            value = counts[0]["tokens"]
            status = (
                "in-range"
                if budget["minimum"] <= value <= budget["maximum"]
                else "below-target"
                if value < budget["minimum"]
                else "above-target"
            )
        else:
            status = "noted"
    return {
        "path": path,
        "role": role,
        "characters": len(text),
        "words": len(text.split()),
        "counts": counts,
        "budget": budget,
        "status": status or "unknown",
        "divergence": _diverges(counts),
    }


def _absent(path: str, budget: dict | None = None) -> dict:
    return {
        "path": path,
        "role": "on-demand",
        "characters": 0,
        "words": 0,
        "counts": [],
        "budget": budget,
        "status": "absent",
        "divergence": False,
    }


def _chapter_budget(book_type: str, depth: str) -> dict:
    minimum, maximum = CHAPTER_TARGETS[(book_type, depth)]
    return {
        "source_line": 24,
        "kind": "target",
        "operator": "range",
        "minimum": minimum,
        "maximum": maximum,
    }


def _sum_rows(rows: list[dict], encoding) -> dict:
    texts = [row for row in rows if row["counts"]]
    counts = [
        {
            "method": "estimate:extractor",
            "tokens": sum(row["counts"][0]["tokens"] for row in texts),
        },
        {
            "method": "estimate:chars/4",
            "tokens": sum(row["counts"][1]["tokens"] for row in texts),
        },
        {
            "method": TOKENIZER_METHOD,
            "tokens": sum(row["counts"][2]["tokens"] for row in texts)
            if encoding is not None
            else None,
            "status": "available" if encoding is not None else "unavailable",
        },
    ]
    return {
        "characters": sum(row["characters"] for row in texts),
        "words": sum(row["words"] for row in texts),
        "counts": counts,
    }


def build_budget_report(
    skill_dir: Path, book_type: str = "text", depth: str = "reference"
) -> dict:
    """Return a deterministic, advisory report without modifying the skill."""
    requested = Path(skill_dir).expanduser()
    if requested.is_symlink():
        raise BudgetReportError("the skill directory must not be a symbolic link")
    try:
        root = requested.resolve(strict=True)
    except OSError as exc:
        raise BudgetReportError("the skill directory does not exist") from exc
    if not root.is_dir():
        raise BudgetReportError("the skill path is not a directory")
    master = root / "SKILL.md"
    if master.is_symlink() or not master.is_file():
        raise BudgetReportError("SKILL.md is missing or is a symbolic link")

    paths = sorted(
        _walk_markdown(root), key=lambda path: path.relative_to(root).as_posix()
    )
    if len(paths) > MAX_SKILL_FILES:
        raise BudgetReportError(
            f"generated skill exceeds the {MAX_SKILL_FILES:,}-file scan limit"
        )
    texts: dict[str, str] = {}
    skipped: list[str] = []
    total_bytes = 0
    for path in paths:
        relative = path.relative_to(root).as_posix()
        if path.is_symlink() or not path.is_file():
            skipped.append(relative)
            continue
        size = path.stat().st_size
        if size > MAX_FILE_BYTES:
            raise BudgetReportError(
                f"{relative} exceeds the {MAX_FILE_BYTES:,}-byte file scan limit"
            )
        total_bytes += size
        if total_bytes > MAX_TOTAL_BYTES:
            raise BudgetReportError(
                f"generated skill exceeds the {MAX_TOTAL_BYTES:,}-byte total scan limit"
            )
        try:
            texts[relative] = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as exc:
            raise BudgetReportError(f"could not read {relative} as UTF-8") from exc

    encoding = _tokenizer_encoding()
    files: list[dict] = []
    resident_rows: list[dict] = []
    on_demand_rows: list[dict] = []
    skill_text = texts["SKILL.md"]
    frontmatter, body = parse_frontmatter(skill_text)
    if frontmatter is not None:
        description = get_scalar(frontmatter, "description")
        if description is not None:
            item = _row("SKILL.md#description", description, "resident", encoding)
            files.append(item)
            resident_rows.append(item)
    else:
        body = skill_text
    item = _row("SKILL.md#body", body, "resident", encoding, BUDGETS["SKILL.md#body"])
    files.append(item)
    resident_rows.append(item)
    core = re.search(r"(?ms)^## Core Frameworks[^\n]*\n(.*?)(?=^## |\Z)", body)
    if core:
        files.append(
            _row(
                "SKILL.md#core-frameworks",
                core.group(1),
                "resident",
                encoding,
                BUDGETS["SKILL.md#core-frameworks"],
            )
        )
    files.append(_row("SKILL.md", skill_text, "resident", encoding, status="info"))

    for relative, text in texts.items():
        if relative == "SKILL.md":
            continue
        if relative.startswith("chapters/"):
            budget = _chapter_budget(book_type, depth)
        else:
            budget = BUDGETS.get(relative)
        item = _row(relative, text, "on-demand", encoding, budget)
        files.append(item)
        on_demand_rows.append(item)
    for optional in ("glossary.md", "patterns.md", "cheatsheet.md"):
        if optional not in texts:
            files.append(_absent(optional, BUDGETS[optional]))
    if not any(row["path"].startswith("chapters/") for row in on_demand_rows):
        files.append(_absent("chapters/*.md", _chapter_budget(book_type, depth)))

    return {
        "advisory": True,
        "book_type": book_type,
        "depth": depth,
        "files": files,
        "skipped": skipped,
        "totals": {
            "resident": _sum_rows(resident_rows, encoding),
            "on-demand": _sum_rows(on_demand_rows, encoding),
            "whole-pack": _sum_rows(resident_rows + on_demand_rows, encoding),
        },
    }


def render_budget_text(report: dict) -> str:
    lines = [
        "Generated Skill Context Budget — advisory estimates, not billing measurements",
        "token methods: estimate:extractor; estimate:chars/4; " + TOKENIZER_METHOD,
    ]
    for item in report["files"]:
        counts = (
            "; ".join(
                f"{entry['method']}={entry['tokens'] if entry['tokens'] is not None else 'unavailable'}"
                for entry in item["counts"]
            )
            or "no counts (absent)"
        )
        lines.append(f"{item['path']} [{item['role']}] {item['status']}: {counts}")
    for name, total in report["totals"].items():
        counts = "; ".join(
            f"{entry['method']}={entry['tokens'] if entry['tokens'] is not None else 'unavailable'}"
            for entry in total["counts"]
        )
        lines.append(f"total {name}: {counts}")
    if report["skipped"]:
        lines.append(
            "skipped symlinks/non-regular files: " + ", ".join(report["skipped"])
        )
    return "\n".join(lines) + "\n"


def count_tokens(text: str) -> int:
    """Real BPE count via tiktoken if available; else the extractor's estimate."""
    try:
        import tiktoken
        enc = tiktoken.get_encoding("cl100k_base")
        return len(enc.encode(text))
    except Exception:
        return estimate_tokens(text)


def token_method() -> str:
    try:
        import tiktoken  # noqa: F401
        return "tiktoken cl100k_base (real BPE)"
    except Exception:
        return (f"extractor estimate: words/{WORDS_PER_TOKEN:g}, "
                f"CJK chars/{CJK_CHARS_PER_TOKEN:g} (tiktoken not installed)")


def split_chapters(text: str) -> list[tuple[int | None, str, str]]:
    """Return [(number, heading, body)], one segment per heading occurrence.

    The text before the first heading is the leading 'front matter / ToC'
    segment (number=None). A chapter number may appear more than once — a ToC
    entry and the real body share a heading format — so callers should pick the
    LARGEST-body occurrence as the real chapter (see best_chapter)."""
    lines = text.splitlines()
    segments: list[tuple[int | None, str, list[str]]] = [(None, "__front__", [])]
    for line in lines:
        num = chapter_number(line)
        if num is not None:
            segments.append((num, line.strip(), []))
        segments[-1][2].append(line)
    return [(n, h, "\n".join(b)) for n, h, b in segments]


def best_chapter(chapters: list[tuple[int | None, str, str]], n: int,
                 tok) -> tuple[str, int] | None:
    """Return (heading, body_tokens) for chapter number `n`, choosing the
    occurrence with the largest body — the real chapter, not a ToC line."""
    cands = [(h, tok(b)) for num, h, b in chapters if num == n]
    return max(cands, key=lambda x: x[1]) if cands else None


def extract_toc(front_matter: str) -> str:
    """Best-effort slice of the ToC block from the front matter."""
    m = toc_pattern.search(front_matter)
    if not m:
        # No explicit ToC: assume the agent skims the whole front matter.
        return front_matter
    # ToC runs from its heading to the end of the front matter.
    return front_matter[m.start():]


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Measure the Discovery Loop Tax on a real book."
    )
    ap.add_argument("--full-text", help="extractor full_text.txt")
    ap.add_argument(
        "--skill-dir", help="generated skill folder (for SKILL.md + chapter sizes)"
    )
    ap.add_argument(
        "--budget-report",
        action="store_true",
        help="report generated-skill context budgets",
    )
    ap.add_argument(
        "--json",
        dest="json_output",
        action="store_true",
        help="emit budget report as JSON",
    )
    ap.add_argument("--book-type", choices=("text", "technical"), default="text")
    ap.add_argument("--depth", choices=("reference", "study"), default="reference")
    ap.add_argument(
        "--target-chapter",
        type=int,
        default=5,
        help="1-based chapter index the question is about",
    )
    ap.add_argument(
        "--core-tokens",
        type=int,
        default=4000,
        help="resident SKILL.md core size if --skill-dir not given (design cap)",
    )
    args = ap.parse_args()

    if args.budget_report:
        if not args.skill_dir:
            ap.error(
                "the following arguments are required with --budget-report: --skill-dir"
            )
        try:
            report = build_budget_report(
                Path(args.skill_dir), args.book_type, args.depth
            )
        except BudgetReportError as exc:
            print(f"budget report: {exc}", file=sys.stderr)
            return 2
        print(
            json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
            if args.json_output
            else render_budget_text(report),
            end="",
        )
        return 0
    if not args.full_text:
        ap.error("the following arguments are required: --full-text")

    full_text = Path(args.full_text).read_text(encoding="utf-8", errors="ignore")
    total = count_tokens(full_text)

    segs = split_chapters(full_text)
    front = segs[0][2]
    chapters = segs[1:]  # [(number, heading, body)]
    if not chapters:
        print("No chapters detected — cannot model discovery. The source may be a\n"
              "technical PDF whose headings were flattened by text extraction; try\n"
              "technical mode (Docling) so chapter structure is preserved.", file=sys.stderr)
        return 1

    toc = extract_toc(front)
    toc_tok = count_tokens(toc)

    # Distinct chapter numbers present (a number can recur: ToC entry + body).
    distinct = sorted({num for num, _, _ in chapters if num is not None})

    # Select the target by chapter NUMBER, taking the largest-body occurrence so
    # a ToC line isn't mistaken for the chapter. Fall back to positional.
    n = args.target_chapter
    best = best_chapter(chapters, n, count_tokens)
    if best is None:
        n = distinct[min(n - 1, len(distinct) - 1)] if distinct else n
        best = best_chapter(chapters, n, count_tokens)
    target_heading, target_raw = best
    prior = best_chapter(chapters, n - 1, count_tokens)
    prior_raw = prior[1] if prior else 0

    # book-to-skill resident cost
    if args.skill_dir:
        sd = Path(args.skill_dir)
        skill_md = sd / "SKILL.md"
        core = count_tokens(skill_md.read_text(encoding="utf-8")) if skill_md.exists() else args.core_tokens
        chs = sorted((sd / "chapters").glob("*.md")) if (sd / "chapters").is_dir() else []
        # use the target chapter file if present, else the average of generated chapters
        comp_chapter = None
        for c in chs:
            if re.search(rf"ch0*{n}\b", c.name):
                comp_chapter = count_tokens(c.read_text(encoding="utf-8"))
                break
        if comp_chapter is None and chs:
            comp_chapter = sum(count_tokens(c.read_text(encoding="utf-8")) for c in chs) // len(chs)
        comp_chapter = comp_chapter or 1000
        core_label = "measured SKILL.md" if skill_md.exists() else "design cap"
    else:
        core = args.core_tokens
        comp_chapter = 1000
        core_label = "design cap (no --skill-dir)"

    dump = total
    skill = core + comp_chapter
    disc_best = toc_tok + target_raw
    disc_loop = toc_tok + target_raw + prior_raw

    def ratio(a: int, b: int) -> str:
        return f"{a / b:.1f}x" if b else "n/a"

    print("Discovery Loop Tax — measured on a real book\n")
    print(f"  token method : {token_method()}")
    print(f"  source       : {Path(args.full_text).name}")
    print(f"  chapters      : {len(distinct)} detected")
    print(f"  target        : chapter {n}  ({target_heading[:60]})")
    print(f"  book total    : {total:,} tokens\n")

    print("  Cost to answer ONE targeted question (tokens entering context):\n")
    print(f"    context-dump      : {dump:>9,}   (resident, re-billed EVERY turn)")
    print(f"    discovery (best)  : {disc_best:>9,}   ToC ({toc_tok:,}) + raw target chapter ({target_raw:,})")
    print(f"    discovery (loop)  : {disc_loop:>9,}   + 1 prior chapter for a missing definition ({prior_raw:,})")
    print(f"    book-to-skill     : {skill:>9,}   core [{core_label}] ({core:,}) + compiled chapter ({comp_chapter:,})\n")

    print("  book-to-skill advantage:")
    print(f"    vs context-dump   : {ratio(dump, skill)} fewer tokens")
    print(f"    vs discovery best : {ratio(disc_best, skill)} fewer tokens")
    print(f"    vs discovery loop : {ratio(disc_loop, skill)} fewer tokens")
    print("\n  Note: the discovery figures are a model using the book's real ToC/chapter")
    print("  sizes; a single read, not a recurring cost. context-dump recurs every turn.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
