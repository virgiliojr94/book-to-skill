#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
venv_path="$repo_root/.venv"
python_command="${PYTHON:-python3}"

if ! command -v "$python_command" >/dev/null 2>&1; then
    printf 'Python 3.9 or newer is required (could not find %s).\n' "$python_command" >&2
    exit 1
fi

"$python_command" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)' || {
    printf 'Python 3.9 or newer is required.\n' >&2
    exit 1
}

"$python_command" -m venv "$venv_path"
"$venv_path/bin/python" -m pip install --editable "$repo_root"
"$venv_path/bin/book-to-skill" --version

printf '\nInstallation complete. Activate the environment with:\n'
printf '  source .venv/bin/activate\n'
printf 'Then run: book-to-skill --help\n'
