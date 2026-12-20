# syntax=docker/dockerfile:1
FROM python:3.12-slim

ARG BUILD_PROFILE=lite
ARG INSTALL_AGENT_CLI=all
# Match your host user so the ./books and ./skills bind mounts stay writable.
ARG APP_UID=1000
ARG APP_GID=1000

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080 \
    B2S_BOOKS_DIR=/data/books \
    B2S_SKILLS_DIR=/data/skills \
    B2S_STATE_DIR=/data/studio \
    BOOK_TO_SKILL_DIR=/opt/book-to-skill

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    curl \
    ca-certificates \
    poppler-utils \
    && rm -rf /var/lib/apt/lists/*

# The core, read-only: the extractor, the converter spec the agent follows
# (SKILL.md + GENERATION.md + references/) and the gate tools the Studio runs.
COPY pyproject.toml README.md LICENSE.md /opt/book-to-skill/
COPY SKILL.md GENERATION.md /opt/book-to-skill/
COPY book_to_skill /opt/book-to-skill/book_to_skill
COPY scripts /opt/book-to-skill/scripts
COPY references /opt/book-to-skill/references
COPY tools /opt/book-to-skill/tools

COPY ui/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN pip install --no-cache-dir /opt/book-to-skill

# Optional 'full' profile adds docling for technical books (code blocks & tables)
RUN if [ "$BUILD_PROFILE" = "full" ]; then \
      pip install --no-cache-dir docling; \
    fi

# Optional agent CLIs (claude | codex | gemini | all | none)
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

# Non-root user. Agent logins live in its home (mounted as volumes by compose).
RUN groupadd --gid "$APP_GID" app \
    && useradd --uid "$APP_UID" --gid "$APP_GID" --create-home --shell /bin/sh app \
    && mkdir -p /data/books /data/skills /data/studio \
       /home/app/.claude /home/app/.codex /home/app/.gemini /home/app/.agents \
    && chown -R app:app /data /home/app \
    && chmod 700 /data/studio

USER app

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD curl -fsS http://localhost:8080/healthz || exit 1

# Inside the container uvicorn listens on all interfaces so Docker can forward
# the port; docker-compose publishes it on 127.0.0.1 of the host only.
CMD ["sh", "-c", "mkdir -p \"$HOME/.claude/skills\" \"$HOME/.agents/skills\" \"$HOME/.gemini/skills\" && ln -sfn /opt/book-to-skill \"$HOME/.claude/skills/book-to-skill\" && ln -sfn /opt/book-to-skill \"$HOME/.agents/skills/book-to-skill\" && ln -sfn /opt/book-to-skill \"$HOME/.gemini/skills/book-to-skill\" && exec uvicorn backend.main:app --host 0.0.0.0 --port 8080"]
