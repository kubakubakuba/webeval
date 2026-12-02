#!/bin/bash
set -e

psql_admin() {
	PGPASSWORD="$POSTGRES_PASSWORD" psql -v ON_ERROR_STOP=1 -q -h "$DB_HOST" -p "$DB_PORT" -U "$POSTGRES_USER" -d "$DB_DATABASE" "$@"
}

echo "Waiting for database to be ready..."
until pg_isready -h "$DB_HOST" -p "$DB_PORT" -U "$POSTGRES_USER"; do
	sleep 1
done
echo "Database is ready!"

# application role, privileges and extensions (superuser, idempotent)
psql_admin -v app_user="$DB_USER" -v app_password="$DB_PASSWORD" -v db_name="$DB_DATABASE" -f /docker-init/sql/app_role.sql

TABLES_COUNT=$(psql_admin -tAc "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'")

# schema: Alembic migrations, run as the application user (owner of the tables); a database created
# by the old schema files is adopted first
echo "Migrating the database schema..."
python -m webeval_common.migrate adopt

if [ "$TABLES_COUNT" -eq 0 ]; then
	# data-only dumps fit the schema revision they were taken from (the sample data and dumps of the
	# old installation: 0001); they are loaded into that revision and migrated with the rest.
	# Triggers are off while loading, like in a full pg_dump restore.
	if [ -n "$DB_INITIAL_DATA_MOUNTED" ] && [ -f "$DB_INITIAL_DATA_MOUNTED" ]; then
		DATA_FILE="$DB_INITIAL_DATA_MOUNTED"
		DATA_REVISION="${DB_INITIAL_DATA_REVISION:-0001}"
	else
		DATA_FILE=/docker-init/sample_data.sql
		DATA_REVISION=0001
	fi
	python -m webeval_common.migrate upgrade "$DATA_REVISION"
	echo "Loading initial data from $DATA_FILE (schema revision $DATA_REVISION)..."
	PGOPTIONS="-c session_replication_role=replica" psql_admin -f "$DATA_FILE" \
		|| echo "WARNING: errors while loading the initial data"
fi

python -m webeval_common.migrate upgrade

# the evaluator container connects with its own restricted role (queue and results only)
if [ -n "$EVAL_DB_USER" ] && [ -n "$EVAL_DB_PASSWORD" ]; then
	echo "Creating evaluator database user '$EVAL_DB_USER'..."
	psql_admin -v eval_user="$EVAL_DB_USER" -v eval_password="$EVAL_DB_PASSWORD" -v db_name="$DB_DATABASE" \
		-f /docker-init/sql/eval_role.sql
else
	echo "WARNING: EVAL_DB_USER / EVAL_DB_PASSWORD not set, the evaluator cannot connect"
fi

echo "Starting web server..."
exec gunicorn -w 3 -b 0.0.0.0:8000 \
	--log-level=info \
	--access-logfile=- \
	--error-logfile=- \
	--capture-output \
	wsgi:app
