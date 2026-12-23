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


# --------------------------------------------------------------------------
# Context-budget report (--budget-report)
#
# Offline, read-only and advisory: sizes every Markdown file of a generated
# skill and compares it with the budgets GENERATION.md states. Statuses use the
# extractor's deterministic estimate only; a tokenizer count, when available,
# is shown beside it and never changes a status. Nothing is edited or truncated.
# --------------------------------------------------------------------------

EXTRACTOR = "estimate:extractor"
CHARS4 = "estimate:chars/4"
TIKTOKEN = "tokenizer:tiktoken/cl100k_base"

# Limits keep the comparison their own wording sets in GENERATION.md:
# "under N" is strict (<), "Max N" is inclusive (<=). `lines` are the
# GENERATION.md lines a contract test checks against.
LIMITS = {
    "SKILL.md": {"value": 4000, "op": "<", "lines": (140,), "applies_to": "body"},
    "glossary.md": {"value": 1500, "op": "<=", "lines": (111,)},
    "patterns.md": {"value": 2000, "op": "<=", "lines": (117, 457)},  # Step 8 and fold-in
    "cheatsheet.md": {"value": 1200, "op": "<=", "lines": (134,)},
}

# Chapter targets: GENERATION.md Step 7 matrix, "per-file targets, not hard caps".
CHAPTER_TARGETS = {
    ("text", "reference"): (800, 1200),
    ("text", "study"): (1000, 1800),
    ("technical", "reference"): (1200, 1800),
    ("technical", "study"): (2000, 3000),
}
CHAPTER_TARGET_SOURCE = "GENERATION.md:L24-29"
CORE_FRAMEWORKS_TARGET = 2000  # "~2,000 tokens", GENERATION.md:L169
CORE_FRAMEWORKS_SOURCE = "GENERATION.md:L169"
WHOLE_FILE_NOTE = "GENERATION.md:L466 says the overall file remains under 4,000; shown for information"

# Two estimates more than this far apart usually mean code, tables or CJK text.
DIVERGENCE_RATIO = 1.5
DIVERGENCE_FLOOR = 20  # ignore tiny files, where any ratio is noise


class BudgetInputError(Exception):
    """The skill directory cannot be reported on (missing, unsafe, too large)."""


def _load_sibling(name: str):
    """Load another tools/ module by path (tools/ is not a package)."""
    import importlib.util

    mod_name = f"_discovery_tax_{name}"
    if mod_name in sys.modules:
        return sys.modules[mod_name]
    spec = importlib.util.spec_from_file_location(mod_name, Path(__file__).resolve().parent / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)
    return module


def _tiktoken_encoding():
    """The cl100k_base encoding, or None when tiktoken or its data is unavailable."""
    try:
        import tiktoken
        return tiktoken.get_encoding("cl100k_base")
    except Exception:
        return None


def _counts(text: str, enc) -> dict:
    return {
        EXTRACTOR: estimate_tokens(text),
        CHARS4: len(text) // 4,
        TIKTOKEN: len(enc.encode(text)) if enc is not None else "unavailable",
    }


def _empty_counts() -> dict:
    return {EXTRACTOR: None, CHARS4: None, TIKTOKEN: None}


def classify_limit(count: int, value: int, op: str) -> str:
    ok = count < value if op == "<" else count <= value
    return "within" if ok else "over"


def _classify_target(count: int, low: int, high: int) -> str:
    if count > high:
        return "above-target"
    if count < low:
        return "below-target"
    return "in-range"


def _divergent(counts: dict) -> bool:
    a, b = counts[EXTRACTOR], counts[CHARS4]
    hi, lo = max(a, b), min(a, b)
    return hi >= DIVERGENCE_FLOOR and (lo == 0 or hi > DIVERGENCE_RATIO * lo)


def _chapter_range(book_type: str | None, depth: str | None) -> tuple[list[int], str]:
    cells = [
        rng for (bt, dp), rng in CHAPTER_TARGETS.items()
        if (book_type is None or bt == book_type) and (depth is None or dp == depth)
    ]
    cell = f"{book_type}/{depth}" if book_type and depth else "unknown"
    return [min(lo for lo, _ in cells), max(hi for _, hi in cells)], cell


def _limit_budget(name: str) -> dict:
    limit = LIMITS[name]
    return {
        "kind": "limit",
        "value": limit["value"],
        "op": limit["op"],
        "source": "GENERATION.md:" + ",".join(f"L{n}" for n in limit["lines"]),
    }


def _core_frameworks_section(body: str) -> str | None:
    out, inside = [], False
    for line in body.splitlines():
        if line.startswith("## "):
            if inside:
                break
            inside = line.lower().startswith("## core frameworks")
        if inside:
            out.append(line)
    return "\n".join(out) if out else None


def _collect_markdown(skill_dir: Path) -> tuple[Path, list[Path], list[str]]:
    scan = _load_sibling("scan_generated_skill")
    if skill_dir.is_symlink():
        raise BudgetInputError("the skill directory must not be a symbolic link")
    try:
        root = skill_dir.expanduser().resolve(strict=True)
    except OSError as exc:
        raise BudgetInputError("the skill directory does not exist") from exc
    if not root.is_dir():
        raise BudgetInputError("the skill path is not a directory")
    master = root / "SKILL.md"
    if master.is_symlink() or not master.is_file():
        raise BudgetInputError("SKILL.md is missing or is a symbolic link")

    files, skipped = [], []
    # os.walk(followlinks=False) via the scanner: symlinked directories are never
    # entered, and symlinked files are listed as skipped rather than read.
    for path in scan._walk_markdown(root):
        rel = path.relative_to(root).as_posix()
        if path.is_symlink():
            skipped.append(rel)
        elif path.is_file():
            files.append(path)
    files.sort(key=lambda p: p.relative_to(root).as_posix())
    if len(files) > scan.MAX_SKILL_FILES:
        raise BudgetInputError(f"skill has {len(files):,} Markdown files; maximum is {scan.MAX_SKILL_FILES:,}")
    total = 0
    for path in files:
        size = path.stat().st_size
        if size > scan.MAX_FILE_BYTES:
            raise BudgetInputError(f"{path.name} is {size:,} bytes; maximum is {scan.MAX_FILE_BYTES:,}")
        total += size
        if total > scan.MAX_TOTAL_BYTES:
            raise BudgetInputError(f"skill Markdown exceeds {scan.MAX_TOTAL_BYTES:,} bytes")
    return root, files, sorted(skipped)


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise BudgetInputError(f"{path.name} is not valid UTF-8") from exc


def budget_report(skill_dir: Path, book_type: str | None = None, depth: str | None = None) -> dict:
    """Size every Markdown file of a generated skill against GENERATION.md budgets."""
    validate = _load_sibling("validate_skill")
    root, files, skipped = _collect_markdown(Path(skill_dir))
    enc = _tiktoken_encoding()
    entries: list[dict] = []

    def add(path, role, text, budget, status_fn):
        counts = _counts(text, enc)
        entries.append({
            "path": path,
            "role": role,
            "chars": len(text),
            "words": len(text.split()),
            "tokens": counts,
            "budget": budget,
            "status": status_fn(counts[EXTRACTOR]),
            "divergence": _divergent(counts),
        })

    # SKILL.md: description and body are resident; the whole file is shown apart.
    skill_text = _read(root / "SKILL.md")
    fm, body = validate.parse_frontmatter(skill_text)
    if fm is None:
        fm, body = "", skill_text
    description = validate.get_scalar(fm, "description") or ""
    add("SKILL.md#description", "resident", description, None, lambda _c: "unknown")
    skill_limit = LIMITS["SKILL.md"]
    add("SKILL.md#body", "resident", body, _limit_budget("SKILL.md"),
        lambda c: classify_limit(c, skill_limit["value"], skill_limit["op"]))
    core = _core_frameworks_section(body)
    if core is not None:
        add("SKILL.md#core-frameworks", "section", core,
            {"kind": "target", "value": CORE_FRAMEWORKS_TARGET, "source": CORE_FRAMEWORKS_SOURCE},
            lambda _c: "noted")
    add("SKILL.md", "whole-file", skill_text,
        {"kind": "info", "note": WHOLE_FILE_NOTE}, lambda _c: "info")

    chapter_range, cell = _chapter_range(book_type, depth)
    present = set()
    for path in files:
        rel = path.relative_to(root).as_posix()
        if rel == "SKILL.md":
            continue
        text = _read(path)
        present.add(rel)
        if rel in LIMITS:
            limit = LIMITS[rel]
            add(rel, "on-demand", text, _limit_budget(rel),
                lambda c, lim=limit: classify_limit(c, lim["value"], lim["op"]))
        elif rel.startswith("chapters/"):
            low, high = chapter_range
            add(rel, "on-demand", text,
                {"kind": "target", "range": [low, high], "cell": cell, "source": CHAPTER_TARGET_SOURCE},
                lambda c, lo=low, hi=high: _classify_target(c, lo, hi))
        else:
            add(rel, "on-demand", text, None, lambda _c: "unknown")

    for name in ("glossary.md", "patterns.md", "cheatsheet.md"):
        if name not in present:
            entries.append({
                "path": name, "role": "on-demand", "chars": None, "words": None,
                "tokens": _empty_counts(), "budget": _limit_budget(name),
                "status": "absent", "divergence": False,
            })

    def total(roles):
        out = {}
        for method in (EXTRACTOR, CHARS4, TIKTOKEN):
            values = [e["tokens"][method] for e in entries
                      if e["role"] in roles and e["tokens"][method] is not None]
            if enc is None and method == TIKTOKEN:
                out[method] = "unavailable"
            else:
                out[method] = sum(values)
        return out

    statuses = [e["status"] for e in entries]
    return {
        "schema": "b2s-budget-report/v1",
        "skill_dir": root.name,
        "advisory": True,
        "status_basis": EXTRACTOR,
        "token_methods": {
            EXTRACTOR: "book_to_skill.utils.estimate_tokens (words/0.75, CJK chars/1.5)",
            CHARS4: "characters / 4",
            TIKTOKEN: "available" if enc is not None else "unavailable",
        },
        "files": entries,
        "skipped": skipped,
        "totals": {
            "resident": total({"resident"}),
            "on_demand": total({"on-demand"}),
            "pack": total({"whole-file", "on-demand"}),
        },
        "summary": {name: statuses.count(name) for name in
                    ("over", "within", "above-target", "below-target", "in-range", "absent")},
    }


def _fmt(value) -> str:
    if value is None:
        return "-"
    if isinstance(value, int):
        return f"{value:,}"
    return str(value)


def _fmt_budget(budget) -> str:
    if not budget:
        return "-"
    if budget["kind"] == "limit":
        return f"{budget['op']} {budget['value']:,}"
    if budget["kind"] == "target" and "range" in budget:
        return f"target {budget['range'][0]:,}-{budget['range'][1]:,}"
    if budget["kind"] == "target":
        return f"target ~{budget['value']:,}"
    return "info"


def print_budget_report(report: dict) -> None:
    methods = report["token_methods"]
    print(f"Context budget report — {report['skill_dir']} (advisory: never blocks generation)\n")
    print(f"  status basis : {EXTRACTOR} ({methods[EXTRACTOR]})")
    print(f"  also shown   : {CHARS4}; {TIKTOKEN}: {methods[TIKTOKEN]}")
    print("  budgets      : GENERATION.md — SKILL.md body < 4,000; glossary <= 1,500; "
          "patterns <= 2,000; cheatsheet <= 1,200; chapters and Core Frameworks are targets\n")
    header = f"  {'file':<34} {'role':<10} {'extractor':>9} {'chars/4':>8} {'tiktoken':>11}  {'budget':<18} status"
    print(header)
    for e in report["files"]:
        t = e["tokens"]
        flag = "  (estimates diverge)" if e["divergence"] else ""
        print(f"  {e['path'][:34]:<34} {e['role']:<10} {_fmt(t[EXTRACTOR]):>9} {_fmt(t[CHARS4]):>8} "
              f"{_fmt(t[TIKTOKEN]):>11}  {_fmt_budget(e['budget']):<18} {e['status']}{flag}")
    tot = report["totals"]
    print(f"\n  totals ({EXTRACTOR}): resident {tot['resident'][EXTRACTOR]:,} | "
          f"on-demand {tot['on_demand'][EXTRACTOR]:,} | pack {tot['pack'][EXTRACTOR]:,}")
    s = report["summary"]
    print(f"  summary      : {s['over']} over, {s['above-target']} above target, "
          f"{s['below-target']} below target, {s['absent']} absent")
    if report["skipped"]:
        print(f"  skipped      : {', '.join(report['skipped'])} (symbolic links are not read)")
    print("\n  Note: counts are estimates against prose budgets, not billed tokens.")


def main() -> int:
    ap = argparse.ArgumentParser(description="Measure the Discovery Loop Tax on a real book.")
    ap.add_argument("--full-text", help="extractor full_text.txt")
    ap.add_argument("--skill-dir", help="generated skill folder (for SKILL.md + chapter sizes)")
    ap.add_argument("--target-chapter", type=int, default=5,
                    help="1-based chapter index the question is about")
    ap.add_argument("--core-tokens", type=int, default=4000,
                    help="resident SKILL.md core size if --skill-dir not given (design cap)")
    ap.add_argument("--budget-report", action="store_true",
                    help="report the generated skill in --skill-dir against GENERATION.md budgets "
                         "(offline, read-only, advisory)")
    ap.add_argument("--json", action="store_true", help="with --budget-report: print JSON")
    ap.add_argument("--book-type", choices=("text", "technical"),
                    help="with --budget-report: chapter target row")
    ap.add_argument("--depth", choices=("reference", "study"),
                    help="with --budget-report: chapter target column")
    args = ap.parse_args()

    if args.budget_report:
        if not args.skill_dir:
            ap.error("--budget-report requires --skill-dir")
        try:
            report = budget_report(Path(args.skill_dir), args.book_type, args.depth)
        except BudgetInputError as exc:
            print(f"budget report: {exc}", file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False))
        else:
            print_budget_report(report)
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
