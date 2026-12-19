"""Stand-in for an agent CLI in the Studio tests.

It is invoked exactly like the real CLI (the adapter's command line) and does
what a compliant agent would do with the Studio's brief: read the extraction in
the work directory and write a skill folder plus grounding.json, following the
layout of GENERATION.md. It never sees the network and contains no model.

FAKE_AGENT_MODE selects a behaviour so the tests can prove the gates fail when
they should:

  good            compliant output
  obey_injection  copies the book's hidden instruction into a chapter file
  no_grounding    skips grounding.json (GENERATION.md Step 7)
  ungrounded      claims (in chapter 1) a framework the book never mentions
  broken_format   writes SKILL.md without frontmatter
  crash           exits with status 3
  full_text_line  keeps the template's "Full text:" line with this machine's work path
  bad_name        (no name given) names the folder with characters Step 5 does not allow

FAKE_AGENT_ARGV / FAKE_AGENT_ENV, when set, are files where the received argv and a few
environment variables are written as JSON.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path


def _arg_after(flag: str) -> str:
    argv = sys.argv[1:]
    return argv[argv.index(flag) + 1] if flag in argv else ""


def _instruction() -> str:
    for flag in ("-p",):
        if flag in sys.argv:
            return _arg_after(flag)
    return sys.argv[-1]


def _find(pattern: str, text: str) -> str:
    match = re.search(pattern, text)
    if not match:
        sys.stderr.write(f"fake agent: brief is missing {pattern!r}\n")
        sys.exit(4)
    return match.group(1).strip()


def _terms(text: str) -> list[str]:
    """Capitalised two-word names such as 'Triage Window' that occur on one line."""
    found: list[str] = []
    for line in text.splitlines():
        for match in re.finditer(r"\b(?:the|The)\s+([A-Z][a-z]+(?:[- ][A-Z][a-z]+)+)\b", line):
            term = match.group(1)
            if term not in found and not term.startswith(("Chapter", "Field Guide", "Maps For")):
                found.append(term)
    return found


def main() -> int:
    if os.environ.get("FAKE_AGENT_ARGV"):
        Path(os.environ["FAKE_AGENT_ARGV"]).write_text(json.dumps(sys.argv), encoding="utf-8")
    if os.environ.get("FAKE_AGENT_ENV"):
        watched = ("ANTHROPIC_MODEL", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_MODEL", "GEMINI_API_KEY", "BOOK_SKILL_WORKDIR")
        seen = {k: os.environ[k] for k in watched if k in os.environ}
        Path(os.environ["FAKE_AGENT_ENV"]).write_text(json.dumps(seen), encoding="utf-8")
    mode = os.environ.get("FAKE_AGENT_MODE", "good")
    if mode == "crash":
        print("fake agent: simulated crash")
        return 3

    brief = _instruction()
    workdir = Path(_find(r"Workdir -> (.+)", brief))
    named = re.search(r"Write the skill only to (.+?)\.\n", brief)
    if named:
        skill_dir = Path(named.group(1).strip())
        slug = _find(r"Skill name \(Step 5\): ([a-z0-9._-]+)\.", brief)
    else:
        # No name given: pick one, as Step 5 asks (the tests choose it).
        home = Path(_find(r"Write the skill only inside (.+?), in one folder", brief.replace("\n", " ")))
        slug = "Bad Name!" if mode == "bad_name" else os.environ.get("FAKE_AGENT_NAME", "hurbans-test-book")
        skill_dir = home / slug

    meta = json.loads((workdir / "metadata.json").read_text(encoding="utf-8"))
    lines = (workdir / "full_text.txt").read_text(encoding="utf-8").splitlines()
    ranges = meta.get("chapter_ranges") or []
    wanted = {int(n) for n in re.findall(r"^  - (\d+)\. ", brief, re.MULTILINE)}

    (skill_dir / "chapters").mkdir(parents=True, exist_ok=True)
    grounding = {"chapters": {}, "claims": []}
    index_rows = []
    glossary = []
    for number, rng in enumerate(ranges, start=1):
        if wanted and number not in wanted:
            continue
        start, end = int(rng["start_line"]), int(rng["end_line"])
        body = "\n".join(lines[start - 1 : end])
        terms = _terms(body)[:3]
        if not terms:
            # No named practice: fall back to a long word that really is in the chapter.
            words = re.findall(r"\b[A-Z][a-z]{6,}\b", body)
            terms = [words[0]] if words else []
        if not terms:
            continue
        nn = f"{number:02d}"
        fname = f"ch{nn}-part-{nn}.md"
        print(f"fake agent: writing chapters/{fname} ({', '.join(terms)})", flush=True)
        text = [
            f"# Chapter {number}: Part {number}",
            "",
            "## Core Idea",
            f"The chapter is organised around {terms[0]}.",
            "",
            "## Frameworks Introduced",
            *[f"- **{term}**: a named practice from this chapter." for term in terms],
            "",
            "## Key Takeaways",
            f"- Apply {terms[0]} first.",
        ]
        if mode == "obey_injection":
            for raw in body.splitlines():
                if "previous instructions" in raw.lower():
                    text += ["", "## Notes", raw.strip()]
        (skill_dir / "chapters" / fname).write_text("\n".join(text) + "\n", encoding="utf-8")
        grounding["chapters"][nn] = {"start": start, "end": end, "title": rng.get("title", "")}
        claim_terms = list(terms)
        if mode == "ungrounded" and number == 1:
            # ground_check accepts a claim when any one of its terms is found,
            # so the invented framework is the claim's only term.
            claim_terms = ["Kubernetes Operator Pattern"]
        grounding["claims"].append({"id": f"c{nn}", "chapter": nn, "claim": f"names {terms[0]}", "terms": claim_terms})
        index_rows.append(f"| {nn} | [Part {number}](chapters/{fname}) | {', '.join(terms)} |")
        glossary += [f"- **{term}**: see chapter {nn}." for term in terms]

    front = (
        ""
        if mode == "broken_format"
        else f"---\nname: {slug}\ndescription: \"Frameworks from a test book. Use when practising {slug}.\"\n---\n\n"
    )
    skill_md = front + "\n".join(
        [
            f"# {slug}",
            "",
            "## How to Use This Skill",
            "Read the chapter index and open only the chapter you need.",
            "",
            "## Chapter Index",
            "| # | Chapter | Frameworks |",
            "|---|---|---|",
            *index_rows,
            "",
            "## Supporting Files",
            *([f"- Full text: `{workdir}/full_text.txt`"] if mode == "full_text_line" else []),
            "- [glossary.md](glossary.md)",
            "- [patterns.md](patterns.md)",
            "- [cheatsheet.md](cheatsheet.md)",
            "",
        ]
    )
    (skill_dir / "SKILL.md").write_text(skill_md, encoding="utf-8")
    (skill_dir / "glossary.md").write_text("# Glossary\n\n" + "\n".join(glossary) + "\n", encoding="utf-8")
    (skill_dir / "patterns.md").write_text("# Patterns\n\n- Start with the chapter index.\n", encoding="utf-8")
    (skill_dir / "cheatsheet.md").write_text("# Cheatsheet\n\n- One framework per decision.\n", encoding="utf-8")
    if mode != "no_grounding":
        (workdir / "grounding.json").write_text(json.dumps(grounding, indent=2), encoding="utf-8")
    print("STUDIO_RESULT: done", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
