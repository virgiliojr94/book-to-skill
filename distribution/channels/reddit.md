# Reddit — draft (not posted)

**Before posting:** read the target subreddit's current rules page. The sitewide rules could not be fetched from a primary source. Do not cross-post in a burst. Use one subreddit per day at most, and only where the rules allow self-links.

**Title:** A lexical fidelity check for skills generated from books, with its limits written down

**Body:**

I maintain book-to-skill, which turns a book or document folder into an Agent Skill.

The part I think is worth a look is the fidelity gate. Each generated claim has to point to terms that appear in its chapter's pages. The check is lexical and page-granular, and it does not read negation. The article has a five-case fixture with raw output, run at a fixed commit, and it lists the five cases that pass and fail, including two where it passes a wrong claim.

Not measured: how often it catches fabrication in real generated skills, and answer accuracy. The token-cost ratios are labelled as estimates.

Article: https://booktoskill.is-a.dev/articles/01-fidelity-gate/
Repository: https://github.com/virgiliojr94/book-to-skill

I would most like to know where this check fails on a book you know well.
