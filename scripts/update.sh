#!/usr/bin/env bash
# Update a running installation: code, Python environments, database schema, services.
# Run as root (the code is owned by root, see setup_services.sh).

set -e

if [ "$EUID" -ne 0 ]; then
	echo "Please run as root (use sudo)"
	exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"
cd "$PROJECT_ROOT"

git pull

export UV_PYTHON=/usr/bin/python3
export UV_PYTHON_DOWNLOADS=never
UV_PROJECT_ENVIRONMENT=/opt/web-venv uv sync --frozen --no-dev --group web --no-editable
UV_PROJECT_ENVIRONMENT=/opt/eval-venv uv sync --frozen --no-dev --no-editable

"$SCRIPT_DIR/migrate_database.sh"

systemctl restart webeval
systemctl restart evaluator
