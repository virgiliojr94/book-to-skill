# Show HN — draft (not posted)

**Blocked until a user can try a skill generation.** The Extraction Demo runs offline and shows extraction only. Show HN guidelines require something people can try. Do not post before DIST-002 steps 4–5 exist, or before the maintainer decides a different try-it path.

**Title:** Show HN: book-to-skill, turn a book into an Agent Skill with a reproducible fidelity check

**Text:**

I built book-to-skill, a converter that turns a book or document folder into an Agent Skill that agents such as Claude Code, Codex and OpenCode can load on demand.

Three things are checkable without trusting me:

- The extraction step runs offline. The Extraction Demo in the repository reproduces its output on a synthetic document. Determinism across machines is a design intent, not something this demo measures.
- A lexical fidelity gate checks that each recorded claim's terms appear in its chapter's pages. A five-case fixture with raw output is in the repository. The article states what it catches and what it misses. For example, it does not read negation.
- The token-cost ratios (24× and 35×) are estimates from an assumed denominator. They are not measured savings.

What is not measured: answer accuracy of generated skills, and any benchmark result. I would rather you test it on a document you own.

Links: [official site](https://booktoskill.is-a.dev/) · [repository](https://github.com/virgiliojr94/book-to-skill) · [claims ledger](https://booktoskill.is-a.dev/articles/03-claims-ledger/)

Feedback on the fidelity gate's limits is the most useful thing right now.
