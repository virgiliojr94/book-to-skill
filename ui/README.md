# Book-to-Skill Studio 0.1

A local web interface for `book-to-skill`. Upload or mount a book (PDF, EPUB,
DOCX, Markdown, HTML, TXT, RTF, MOBI/AZW), review the chapters the core detects,
compile a skill with the coding agent you already use, and browse, edit, check
or export the skills in your library.

**One compilation engine, many interfaces.** The Studio does not extract,
generate or validate on its own. It calls the same pieces a terminal user runs:

| Step | What runs |
|---|---|
| Extract | `scripts/extract.py` (no fallback extractor) |
| Compile | your agent CLI follows `SKILL.md` + `GENERATION.md` |
| Check | `tools/validate_skill.py`, `tools/scan_generated_skill.py`, `tools/ground_check.py` |
| Provenance | `tools/write_skill_provenance.py` |

The Studio adds one check of its own: the skill must not mention paths of
this machine (such as the extraction work folder, which is deleted after the job).

Leave **Skill name** empty and the agent names the skill from the book's title
and author, as Step 5 of `SKILL.md` describes. The generated text follows the
language picked in **Create skill**; chapter titles, framework names and code
stay as the author wrote them.

A skill enters the library only if every check passes. A skill that fails stays
out of the library, and the job log shows which check failed and why. The
output has the same layout as a conventional run (`SKILL.md`, `chapters/`,
`glossary.md`, `patterns.md`, `cheatsheet.md`, `provenance.json`).

## Quick start (Docker)

```bash
cd ui
cp .env.example .env        # optional
docker compose up --build -d
docker compose logs book-to-skill-ui | grep token
```

Open the address printed in the log, `http://127.0.0.1:8090/#token=...`. The
browser keeps the token; you only need the link once. The Studio listens on
`127.0.0.1` only.

Then sign in to an agent once (the login is kept in a Docker volume):

```bash
docker exec -it book-to-skill-studio claude auth login     # or: codex login --device-auth / gemini
```

You can also sign in from **Connect account** in the top bar.

## Running without Docker

```bash
pip install -e .                      # from the repository root: the core
pip install -r ui/requirements.txt
cd ui && B2S_PUBLIC_URL=http://127.0.0.1:8090 uvicorn backend.main:app --host 127.0.0.1 --port 8090
```

`B2S_PUBLIC_URL` only sets the address printed with the token. The agent CLI
(`claude`, `codex` or `gemini`) must be installed and signed in on your machine.
`BOOK_TO_SKILL_DIR` points the Studio at the core (default: the repository root).

## Agents

| Agent | How it runs |
|---|---|
| Claude Code | `claude -p` with `--allowedTools` limited to reading the core and the job folder, writing inside the job folder, and running the core's check scripts. Web tools are denied. |
| Codex | `codex exec --sandbox workspace-write` in the job folder (writes stay in the job folder, no network for commands). |
| Gemini CLI | `gemini -p` with `--allowed-tools` limited the same way as Claude Code. |

Pick a model per agent in **Create skill** (default: the agent's own default).
The list is fetched live and cached for 10 minutes (**Refresh list** forces it):

| Agent | Where the list comes from |
|---|---|
| Claude Code (login) | Claude Code's aliases `opus`, `sonnet`, `haiku`, which the CLI resolves to the newest version |
| Claude Code (API key opt-in) | Anthropic `/v1/models` |
| Codex | `codex debug models`, then OpenAI `/v1/models` with the API-key opt-in |
| Gemini CLI | Google `v1beta/models` when a Gemini key is saved |
| Skill Chat | each provider's model list with its saved key; Ollama `/api/tags` |

When none of these answers, the community catalog [models.dev](https://models.dev)
is used, and only then the short list in the code, labelled as a fallback.
models.dev also supplies per-token prices (shown for API-key billing) and marks
retired models, which are hidden. Set `B2S_MODELS_DEV=0` to skip it. This follows
the approach of OpenClaw (live catalogs with cache and kept rows on failure),
OmniRoute (models.dev for prices and status) and PicoClaw (`/models` and
`/api/tags` fetching), all MIT. With a subscription login, models use your
plan's quota. Model and API
key variables from the environment (`ANTHROPIC_MODEL`, `ANTHROPIC_API_KEY`, ...)
are not passed to the agent, so it runs on your own login with the model you
picked. Set `B2S_AGENT_USE_API_KEY=1` to pass a saved API key instead.

No adapter disables the agent's permission checks: book text is untrusted
input. The brief the Studio sends answers the spec's questions in advance
(purpose, depth, name, chapter selection) and tells the agent to treat the
book's text as data.

## Security model

- Binds to `127.0.0.1` (`docker-compose.yml` publishes `127.0.0.1:${B2S_PORT}`).
- Every `/api/*` request needs the access token (`X-B2S-Token` header; GET
  requests may use `?token=` for streams and downloads). Set `B2S_TOKEN` to fix
  it, otherwise it is generated on first start and stored with mode 0600.
- Uploads are streamed to disk and limited by `B2S_MAX_UPLOAD_MB` (default 100).
- The container runs as a non-root user; agent logins live in its home.
- The Ollama address used by Skill Chat must be `http(s)` to `localhost`,
  `host.docker.internal` or a host in `B2S_OLLAMA_ALLOWED_HOSTS`.
- Extracted book text stays in a per-job work folder that is removed when the
  job ends. Saved keys and gate reports live in the Studio state folder
  (`B2S_STATE_DIR`), never inside the skills library.

## Library

- **Quality panel:** the result of each check for the selected skill, with the
  failing check's output.
- **Edit:** saving a Markdown file runs the format validator and the injection
  scan again and shows the result.
- **Import .zip:** an existing skill (with `SKILL.md` at the root or in one
  folder) is checked before it is added.
- **Export .zip:** skills made from third-party works should stay private unless
  you have the right to share them.
- **Skill Chat:** an optional helper that answers questions from a skill in the
  library using an API key or Ollama (Connect account). It never generates skills.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `B2S_PORT` | `8090` | Host port (compose) |
| `B2S_TOKEN` | generated | Fixed access token |
| `B2S_MAX_UPLOAD_MB` | `100` | Upload limit |
| `B2S_AGENT_TIMEOUT` | `3600` | Seconds before a compile job is stopped |
| `B2S_EXTRACT_TIMEOUT` | `600` | Seconds before an extraction is stopped |
| `B2S_STATE_DIR` | `ui/data/studio` (`/data/studio` in Docker) | Token, keys, jobs, gate reports |
| `B2S_OLLAMA_ALLOWED_HOSTS` | empty | Extra hosts allowed for Ollama |
| `B2S_MODELS_DEV` | on | Use models.dev for prices, retired-model filtering and as a list fallback |
| `B2S_AGENT_USE_API_KEY` | off | Pass the saved API key to the agent CLI instead of its login |
| `B2S_CHAT_<PROVIDER>_MODEL` | provider default | Skill Chat model (`ANTHROPIC`, `OPENAI`, `GEMINI`, `GROQ`, `OLLAMA`) |
| `INSTALL_AGENT_CLI` | `all` | Agent CLIs in the image: `all`, `claude`, `codex`, `gemini`, `none` |
| `BUILD_PROFILE` | `lite` | `full` adds docling for technical books |
| `APP_UID` / `APP_GID` | `1000` | Container user, to match your host user for the bind mounts |

## Tests

```bash
python -m pytest -q ui/tests
```

The tests run the real extractor, the real check tools and the real API. The
agent is replaced by `ui/tests/fake_agent.py`, which writes a skill the way a
compliant agent would, or misbehaves on purpose (copies a hidden instruction
from the book, skips `grounding.json`, invents a framework, breaks the
frontmatter, crashes) to show that each check stops the skill.

## Not in 0.1

Behavioral evaluation, version comparison, incremental updates and multi-agent
distribution are on the roadmap (0.3 and 0.4). The interface shows only what
exists: check results and provenance, no quality or performance numbers that
the project has not measured.
