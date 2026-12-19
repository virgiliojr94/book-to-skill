# Book-to-Skill Studio (Docker Web UI)

Optional, self-contained Docker web interface for `book-to-skill`. Upload or mount books (PDF, EPUB, DOCX, Markdown, HTML, TXT), inspect detected chapters, compile on-demand Agent Skills (`SKILL.md`, `chapters/`, `cheatsheet.md`, `glossary.md`, `evidence.json`), and preview, edit, or download them as `.zip`.

## Quick Start (Docker)

```bash
cd ui
cp .env.example .env   # optional — you can also sign in or add keys inside the UI
docker compose up --build
```

Open **http://localhost:8090** in your browser.

### Connecting Accounts (OAuth & API Keys)

Click **Conectar Conta** in the top bar:
- **OAuth (Subscription):** Sign in directly through the UI with **Claude (Pro/Max)**, **ChatGPT / Codex (Plus/Pro)**, or **Google Gemini** — sessions persist across container restarts in Docker volumes.
- **API Keys / Local:** Save **Google Gemini**, **Groq**, **Anthropic**, **OpenAI**, or connect to a host **Ollama** instance (`http://host.docker.internal:11434`).
- **Offline Structural Mode:** Extract and split chapters into a base skill without any external API call.

### Build Options

- `BUILD_PROFILE=lite` *(default)*: uses `poppler-utils`, `pypdf`, `pdfminer.six`, `ebooklib`, and `python-docx`.
- `BUILD_PROFILE=full`: adds `docling` for technical books with complex code blocks and tables.
- `INSTALL_AGENT_CLI=all|claude|codex|gemini|none`: controls which agent CLIs are bundled in the container.

## Using the CLI Inside Docker

The container includes the standalone `book-to-skill` CLI and a copy of the
repository under `/opt/book-to-skill`.

Start the services:

```bash
cd ui
docker compose up --build -d
```

Check the installed version:

```bash
docker exec book-to-skill-studio book-to-skill --version
```

Open an interactive shell:

```bash
docker exec -it book-to-skill-studio bash
book-to-skill --help
book-to-skill --check
```

To process a document mounted by Docker Compose, place it in `ui/books` and
run:

```bash
docker exec book-to-skill-studio book-to-skill \
  /data/books/my-book.pdf \
  --mode text \
  --install-missing no
```

The extraction work directory is temporary unless `BOOK_SKILL_WORKDIR` is set.
The Docker UI volumes are mounted at:

```text
/data/books  # source documents
/data/skills # generated skills
```

You can mount one-off documents or output directories directly:

```bash
docker run --rm \
  -v "$PWD:/work" \
  -w /work \
  book-to-skill-ui book-to-skill /work/book.pdf --version
```

The Docker Compose command also supports PDF page evidence:

```bash
docker exec book-to-skill-studio book-to-skill \
  /data/books/my-book.pdf \
  --pdf-page-sidecar \
  --install-missing no
```

If you build a standalone image, keep the build context at the repository root:

```bash
docker build -f ui/Dockerfile -t book-to-skill-ui .
docker run --rm book-to-skill-ui book-to-skill --version
```

Useful flags:

```text
--version                         Print the installed package version
--help                            Print CLI usage
--check                           Report installed extractors
--mode text|technical             Select text or technical extraction
--install-missing ask|yes|no      Control optional dependency installation
--pdf-page-sidecar                Include page-level PDF evidence
```

## Running UI Tests

```bash
python -m unittest discover -s ui/tests -v
```
