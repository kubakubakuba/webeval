#!/usr/bin/env bash
# Bring the database schema up to date and (re)create the evaluator's restricted role.
# Safe to run repeatedly; run by setup_services.sh and update.sh.
#
# A database created before the migrations existed (by the old SQL schema files) is adopted:
# stamped as the baseline revision, then upgraded.

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"
PYTHON=${WEBEVAL_PYTHON:-/opt/web-venv/bin/python}
ENV_FILE="$PROJECT_ROOT/.env"

if [ ! -x "$PYTHON" ]; then
	echo "[ERROR] $PYTHON not found, run ./setup_services.sh first (or set WEBEVAL_PYTHON)"
	exit 1
fi

# read single values literally, without evaluating the .env file
env_get() { grep -E "^$1=" "$ENV_FILE" | tail -n 1 | cut -d= -f2-; }

echo "Migrating the database schema..."
"$PYTHON" -m webeval_common.migrate --env-file "$ENV_FILE" adopt
"$PYTHON" -m webeval_common.migrate --env-file "$ENV_FILE" upgrade
"$PYTHON" -m webeval_common.migrate --env-file "$ENV_FILE" current

EVAL_DB_USER="$(env_get EVAL_DB_USER)"
EVAL_DB_PASSWORD="$(env_get EVAL_DB_PASSWORD)"
if [ -n "$EVAL_DB_USER" ]; then
	if [ -z "$EVAL_DB_PASSWORD" ]; then
		echo "[ERROR] EVAL_DB_PASSWORD must be set together with EVAL_DB_USER"
		exit 1
	fi
	echo "Creating evaluator database user '$EVAL_DB_USER'..."
	DB_HOST="$(env_get DB_HOST)"; DB_PORT="$(env_get DB_PORT)"; DB_DATABASE="$(env_get DB_DATABASE)"
	POSTGRES_USER="$(env_get POSTGRES_USER)"
	PGPASSWORD="$(env_get POSTGRES_PASSWORD)" psql -v ON_ERROR_STOP=1 -q \
		-h "${DB_HOST:-localhost}" -p "${DB_PORT:-5432}" -U "${POSTGRES_USER:-postgres}" -d "${DB_DATABASE:-qtrvsim_web_eval}" \
		-v eval_user="$EVAL_DB_USER" -v eval_password="$EVAL_DB_PASSWORD" -v db_name="${DB_DATABASE:-qtrvsim_web_eval}" \
		-f "$SCRIPT_DIR/sql/eval_role.sql"
	echo "[OK] Evaluator database user ready"
else
	echo "[WARNING] EVAL_DB_USER not set, the evaluator will share the application database user"
fi
