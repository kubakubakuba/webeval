---
outline: deep
---

# Deployment

## Docker automatic deployment

### Requirements

To be able to succesfully register users, you will need a working email address. You can easily use any email provider, put the necessary configuration in the [`variables.env`](https://gitlab.fel.cvut.cz/b35apo/qtrvsim-eval-web/-/blob/main/scripts/docker/variables.env?ref_type=heads).

By default, the application creates an admin account with the default credentials set to `admin` and `admin`. This can again be configured.

### Docker setup

The application can be deployed using Docker compose. The [`docker-compose.yml`](https://gitlab.fel.cvut.cz/b35apo/qtrvsim-eval-web/-/blob/main/scripts/docker/docker-compose.yml?ref_type=heads) file is located in the directory [`scripts/docker`](https://gitlab.fel.cvut.cz/b35apo/qtrvsim-eval-web/-/tree/main/scripts/docker?ref_type=heads). Configuration of the necessary variables can be done in the [`variables.env`](https://gitlab.fel.cvut.cz/b35apo/qtrvsim-eval-web/-/blob/main/scripts/docker/variables.env?ref_type=heads) files, which is read while creating the Docker containers.

You will need to have `docker` and `docker compose` installed on your machine.

You can install docker from [here](https://docs.docker.com/engine/install/), and docker-compose from [here](https://docs.docker.com/compose/install/linux/).

Then you can deploy the application by running:
```bash
cd scripts/docker
docker compose build
docker compose up
```

To delete the containers, you can run:
```bash
docker compose down
```

If you wish to delete the volumes as well, you can run:
```bash
docker volume rm <volume_name>
```

3 Docker containers are created:

- `web` - the main container with the web application (the frontend and the backend)
- `db` - the database container with the PostgreSQL database
- `evaluator` - the evaluator container what evaluates the submissions uploaded (evaluation backend)

:::info
The application is then available on `localhost:8000`, port can be changed in the [`docker-compose.yml`](https://gitlab.fel.cvut.cz/b35apo/qtrvsim-eval-web/-/blob/main/scripts/docker/docker-compose.yml?ref_type=heads) file.
:::

## Manual deployment

The scripts in [`scripts/`](https://gitlab.fel.cvut.cz/b35apo/qtrvsim-eval-web/-/tree/main/scripts) set up a Debian host; [`scripts/README.md`](https://gitlab.fel.cvut.cz/b35apo/qtrvsim-eval-web/-/blob/main/scripts/README.md) lists the steps in order.

### Requirements

- Debian (Trixie) with `bubblewrap`, `qtrvsim`, `gcc-riscv64-unknown-elf`, `make` (submissions are compiled and simulated in a bubblewrap sandbox, unprivileged user namespaces must be allowed)
- `PostgreSQL`
- `Python 3.11+` and [`uv`](https://docs.astral.sh/uv/): the Python dependencies of both services are pinned in `pyproject.toml` / `uv.lock`
- `Apache2` / `Nginx` as a reverse proxy in front of `gunicorn`

### Setup

```bash
git clone https://gitlab.fel.cvut.cz/b35apo/qtrvsim-eval-web.git /opt/qtrvsim-eval-web
cd /opt/qtrvsim-eval-web/scripts
cp ../.env.example ../.env    # fill in the secrets
sudo ./install_requirements.sh
sudo ./setup_psql.sh
sudo ./create_database.sh     # database, application role
sudo ./setup_services.sh      # Python environments, schema migrations, users, systemd services
sudo ./setup_apache2.sh
```

The web application runs as `qtrvsim-web` (`gunicorn wsgi:app`), the evaluator as `qtrvsim-eval` with its own restricted database role.

### Updating

```bash
sudo /opt/qtrvsim-eval-web/scripts/update.sh
```

pulls the code, syncs the Python environments with `uv.lock`, applies new database migrations and restarts both services.

### Database schema

The schema is defined by Alembic migrations in `common/webeval_common/migrations` (models in `common/webeval_common/models.py`). `scripts/migrate_database.sh` applies them; a database created before the migrations existed is adopted automatically. See [Database](./database) for the data model.

Revision `0002` converts the results of the old installation: scores, logs and sources move to the submission rows, and every best score stays paired with the source that earned it. Back up the database before the first upgrade (`scripts/pg_dump.sh`).

In Docker, a data-only dump given in `DB_INITIAL_DATA` is loaded into an empty database at the schema revision it was taken from (`DB_INITIAL_DATA_REVISION`, default `0001`, the old installation) and then migrated.

Settings the old installation kept in files (`web/config/.submit.disable`, `web/config/filter/`) are moved to the database at the first start after the upgrade; see [Database](./database#other-tables).

### Rate limits

Logins, registrations, verification, password resets and submissions are rate limited per client
address. The counters live in the database (`rate_limits` table), so the limits hold across all
gunicorn workers. `RATELIMIT_STORAGE_URI` can move them elsewhere, e.g. `redis://localhost:6379`
(install the `redis` Python package), or `memory://` to count per worker. Behind a reverse proxy
the client address comes from `X-Forwarded-For` (one trusted proxy).

### Monitoring

`GET /healthz` answers `200` with a JSON summary (queue length, waiting time of the oldest queued
submission, seconds since an evaluator was last seen) when the database works and an evaluator was
alive in the last 5 minutes (`HEALTH_EVALUATOR_STALE_SECONDS`), and `503` otherwise. It needs no
login and shows no user data. The admin panel's queue page shows the details.

### Content Security Policy

The application sends a strict `Content-Security-Policy`: scripts only from its own static files and
the KaTeX CDN (`https://cdn.jsdelivr.net`), no inline scripts or event handlers. A reverse proxy
must not replace this header. Page scripts live in `web/static/js/`; templates attach behaviour with
`data-*` attributes (`data-post`, `data-href`, `data-submit`, `data-call`, … described in
`web/static/js/page.js`) and pass data in `<script type="application/json" id="page-data">`. The test
suite fails when a template contains an inline script or `on…=` handler.

### Evaluator settings

Set in `scripts/evaluator.service` (systemd) or the `evaluator` service of `docker-compose.yml`:

| Variable | Default | |
|---|---|---|
| `SOURCE_RETENTION_DAYS` | 365 | sources and logs of submissions that are neither the last nor the best of their user and task are removed after this many days, `0` keeps them |
| `EVAL_POLL_SECONDS` | 30 | queue poll interval; new submissions wake the evaluator immediately |
| `EVAL_LEASE_SECONDS` | 900 | a claimed submission is evaluated again when its evaluator did not finish within this time |
| `EVAL_MAX_LOG_CHARS` | 262144 | longer evaluation logs keep their beginning and end |
| `SANDBOX_SECCOMP` | 1 | `0` runs the sandbox without the seccomp filter (only for machines other than x86_64 and aarch64) |

Several evaluator processes may run at the same time.

### Tests

```bash
uv sync --all-groups
TEST_PG_ADMIN_URL=postgresql+psycopg://postgres:PASSWORD@localhost:5432/postgres uv run pytest
```
