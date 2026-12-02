# Manual Setup

For testing, start the testing environment

```bash
./scripts/testing_environment.sh
```

this will set up Debian Trixie which you can then try the setup inside of (with the webeval already copied over)

# Setup

```bash
git clone https://gitlab.fel.cvut.cz/b35apo/qtrvsim-eval-web /opt/qtrvsim-eval-web
cd /opt/qtrvsim-eval-web
```

```bash
cd scripts
chmod +x *.sh
cp ../.env.example ../.env
```

```bash
./install_requirements.sh
source ~/.local/bin/env
```

```bash
./setup_psql.sh
```

```bash
./create_database.sh
```

Creates the database, the application role and the `uuid-ossp` extension (PostgreSQL superuser).

```bash
./setup_services.sh
```

Installs the Python environments from `uv.lock`, creates or upgrades the schema
(`./migrate_database.sh`: Alembic migrations in `common/webeval_common/migrations`, then the
evaluator's restricted database role) and starts the services.

(optional, after the schema exists)
```bash
./import_data.sh ../docker/webeval_sample_data.sql
```

```bash
./setup_wiki.sh
```

```bash
./setup_apache2.sh
```




# Updating

```bash
sudo ./scripts/update.sh
```

Pulls the code, syncs both Python environments with `uv.lock`, applies new migrations and restarts
the services.

# Database migrations

The schema is managed by Alembic (`python -m webeval_common.migrate`, run with the web environment):

```bash
/opt/web-venv/bin/python -m webeval_common.migrate --env-file .env current   # schema revision
/opt/web-venv/bin/python -m webeval_common.migrate --env-file .env upgrade   # apply new migrations
```

A database created before the migrations existed is adopted automatically by `migrate_database.sh`
(`adopt`: stamped as the baseline `0001`, which is the production schema of commit ea811f2, then
upgraded). To check beforehand that an existing database really is at the baseline, compare
`pg_dump --schema-only --no-owner` of it with a scratch database created by
`python -m webeval_common.migrate upgrade 0001`.

# Tests

```bash
uv sync --all-groups
TEST_PG_ADMIN_URL=postgresql+psycopg://postgres:PASSWORD@localhost:5432/postgres uv run pytest
```

The tests create (and drop) their own database. Sandbox and evaluator tests need `bwrap`,
`qtrvsim_cli` and `riscv64-unknown-elf-gcc`, they are skipped when these are missing.
