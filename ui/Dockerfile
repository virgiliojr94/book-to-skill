# syntax=docker/dockerfile:1
FROM python:3.12-slim

ARG BUILD_PROFILE=lite
ARG INSTALL_AGENT_CLI=all

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080 \
    B2S_BOOKS_DIR=/data/books \
    B2S_SKILLS_DIR=/data/skills \
    BOOK_TO_SKILL_DIR=/opt/book-to-skill

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    curl \
    ca-certificates \
    poppler-utils \
    && rm -rf /var/lib/apt/lists/*

# Use the local book-to-skill repository directly from the build context
COPY pyproject.toml README.md LICENSE.md /opt/book-to-skill/
COPY SKILL.md /opt/book-to-skill/SKILL.md
COPY book_to_skill /opt/book-to-skill/book_to_skill
COPY scripts /opt/book-to-skill/scripts
COPY references /opt/book-to-skill/references

COPY ui/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN pip install --no-cache-dir /opt/book-to-skill

# Optional 'full' profile adds docling for technical books (code blocks & tables)
RUN if [ "$BUILD_PROFILE" = "full" ]; then \
      pip install --no-cache-dir docling; \
    fi

# Optional agent CLIs for OAuth login (claude | codex | gemini | all | none)
RUN if [ "$INSTALL_AGENT_CLI" != "none" ]; then \
      curl -fsSL https://deb.nodesource.com/setup_22.x | bash - \
      && apt-get install -y --no-install-recommends nodejs \
      && rm -rf /var/lib/apt/lists/*; \
      if [ "$INSTALL_AGENT_CLI" = "claude" ] || [ "$INSTALL_AGENT_CLI" = "all" ]; then npm install -g @anthropic-ai/claude-code; fi; \
      if [ "$INSTALL_AGENT_CLI" = "codex" ] || [ "$INSTALL_AGENT_CLI" = "all" ]; then npm install -g @openai/codex; fi; \
      if [ "$INSTALL_AGENT_CLI" = "gemini" ] || [ "$INSTALL_AGENT_CLI" = "all" ]; then npm install -g @google/gemini-cli; fi; \
    fi

COPY ui/backend ./backend
COPY ui/frontend ./frontend

RUN mkdir -p /data/books /data/skills

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD curl -fsS http://localhost:8080/api/health || exit 1

CMD ["sh", "-c", "mkdir -p /root/.claude/skills /root/.agents/skills /root/.gemini/skills && ln -sfn /opt/book-to-skill /root/.claude/skills/book-to-skill && ln -sfn /opt/book-to-skill /root/.agents/skills/book-to-skill && ln -sfn /opt/book-to-skill /root/.gemini/skills/book-to-skill && exec uvicorn backend.main:app --host 0.0.0.0 --port 8080"]
