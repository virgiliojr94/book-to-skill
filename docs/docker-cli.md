---
description: "Use the book-to-skill standalone CLI inside Docker, inspect the version, check extractors, and process mounted documents."
---

# Book-to-Skill CLI with Docker

Docker is useful when you want the standalone extractor without installing
Python dependencies on the host.

## Start the Docker UI image

The repository includes Docker Compose configuration for the Studio UI and the
standalone CLI:

```bash
cd ui
docker compose up --build -d
```

The default UI address is <http://localhost:8090>.

## Check the version

```bash
docker exec book-to-skill-studio book-to-skill --version
```

Expected output:

```text
book-to-skill 2.1.0
```

## Check the CLI

```bash
docker exec book-to-skill-studio book-to-skill --help
docker exec book-to-skill-studio book-to-skill --check
```

For an interactive shell:

```bash
docker exec -it book-to-skill-studio bash
```

## Process mounted books

Compose mounts `ui/books` and `ui/skills` into the container:

```text
ui/books  -> /data/books
ui/skills -> /data/skills
```

Copy a source file into `ui/books`, then run:

```bash
docker exec book-to-skill-studio book-to-skill \
  /data/books/my-book.pdf \
  --mode text \
  --install-missing no
```

The extractor writes its work files to a temporary work directory inside the
container. For a stable work directory, set it explicitly:

```bash
docker exec \
  -e BOOK_SKILL_WORKDIR=/data/skills/my-book-work \
  book-to-skill-studio \
  book-to-skill /data/books/my-book.pdf --install-missing no
```

Do not use the source or output book directories for the work directory unless
you manage cleanup deliberately.

## Use technical PDF extraction

Build the `full` profile to include Docling:

```bash
cd ui
BUILD_PROFILE=full docker compose up --build -d

docker exec book-to-skill-studio book-to-skill \
  /data/books/technical-book.pdf \
  --mode technical \
  --install-missing no
```

The `lite` profile uses the text extraction chain and Poppler tools.

## Use page-level PDF evidence

```bash
docker exec book-to-skill-studio book-to-skill \
  /data/books/my-book.pdf \
  --pdf-page-sidecar \
  --install-missing no
```

## Build and run a standalone image

```bash
docker build -f ui/Dockerfile -t book-to-skill-ui .
docker run --rm book-to-skill-ui book-to-skill --version
docker run --rm book-to-skill-ui book-to-skill --check
```

Mount a host document and process it from a throwaway container:

```bash
docker run --rm \
  -v "$PWD:/work" \
  book-to-skill-ui \
  book-to-skill /work/my-book.pdf --install-missing no
```

On Windows PowerShell, mount the current directory with:

```powershell
docker run --rm `
  -v "${PWD}:/work" `
  book-to-skill-ui `
  book-to-skill /work/my-book.pdf --install-missing no
```

## CLI flags

| Flag | Purpose |
|---|---|
| `--version`, `-v`, `-V` | Print the package version |
| `--help`, `-h` | Print usage |
| `--check` | Report optional extractors |
| `--mode text` | Prefer the text extraction chain |
| `--mode technical` | Prefer Docling for technical PDFs |
| `--install-missing ask` | Ask before installing missing packages |
| `--install-missing yes` | Install missing packages automatically |
| `--install-missing no` | Use available fallbacks only |
| `--pdf-page-sidecar` | Add page-level PDF text evidence |

The Docker interface and the standalone CLI share the same extracted document
engine. Use the UI for visual chapter inspection and skill generation; use the
container CLI for automation and scripting.
