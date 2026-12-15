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

## Running UI Tests

```bash
python -m unittest discover -s ui/tests -v
```
