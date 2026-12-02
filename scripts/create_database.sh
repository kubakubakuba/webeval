#!/usr/bin/env bash

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"

if [ -f "$PROJECT_ROOT/.env" ]; then
	export $(grep -v '^#' "$PROJECT_ROOT/.env" | xargs)
else
	echo "Error: .env file not found at $PROJECT_ROOT/.env"
	exit 1
fi

POSTGRES_USER=${POSTGRES_USER:-postgres}
DB_HOST=${DB_HOST:-localhost}
DB_PORT=${DB_PORT:-5432}
DB_DATABASE=${DB_DATABASE:-qtrvsim_web_eval}

echo "Creating database '$DB_DATABASE'..."
echo "Database host: $DB_HOST:$DB_PORT"
echo "Postgres user: $POSTGRES_USER"
echo "App user: $DB_USER"
echo ""

DB_EXISTS=$(PGPASSWORD="$POSTGRES_PASSWORD" psql -h "$DB_HOST" -p "$DB_PORT" -U "$POSTGRES_USER" -tAc "SELECT 1 FROM pg_database WHERE datname='$DB_DATABASE'" 2>/dev/null || echo "")

if [ "$DB_EXISTS" != "1" ]; then
	echo "Creating database..."
	PGPASSWORD="$POSTGRES_PASSWORD" psql -h "$DB_HOST" -p "$DB_PORT" -U "$POSTGRES_USER" <<-EOSQL
		CREATE DATABASE $DB_DATABASE;
EOSQL
	echo "[OK] Database created"
else
	echo "Database already exists"
fi

# Database bootstrap (needs the PostgreSQL superuser): application role, privileges, extensions.
# The schema itself is created by the migrations (scripts/migrate_database.sh, run by setup_services.sh).
echo "Creating application database user '$DB_USER'..."
PGPASSWORD="$POSTGRES_PASSWORD" psql -v ON_ERROR_STOP=1 -q -h "$DB_HOST" -p "$DB_PORT" -U "$POSTGRES_USER" -d "$DB_DATABASE" \
	-v app_user="$DB_USER" -v app_password="$DB_PASSWORD" -v db_name="$DB_DATABASE" -f "$SCRIPT_DIR/sql/app_role.sql"
echo "[OK] Database user ready"

echo ""
echo "[OK] Database bootstrap complete, the schema is created by ./setup_services.sh (migrations)"
