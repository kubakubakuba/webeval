---
outline: deep
---

# Database

WebEval uses PostgreSQL. The schema is created and changed by Alembic migrations in
[`common/webeval_common/migrations`](https://gitlab.fel.cvut.cz/b35apo/qtrvsim-eval-web/-/tree/main/common/webeval_common/migrations),
and the same schema is described by the SQLAlchemy models in
[`common/webeval_common/models.py`](https://gitlab.fel.cvut.cz/b35apo/qtrvsim-eval-web/-/blob/main/common/webeval_common/models.py).
The test suite fails when the two disagree.

```sh
python -m webeval_common.migrate --env-file .env upgrade   # bring a database to the current schema
python -m webeval_common.migrate --env-file .env current   # show its revision
python -m webeval_common.migrate --env-file .env check     # models == migrated schema?
```

A database created by the old SQL schema files (before Alembic) is adopted with
`python -m webeval_common.migrate adopt` and then upgraded; `scripts/migrate_database.sh` and the
Docker entrypoint do both.

## Submissions and results

Every upload (browser, user API, admin API, Git push) is one row in `submissions`. The row is the
authoritative record of that upload: its source, its place in the evaluation queue and, once
evaluated, its result. `results` only points to two of these rows per user and task:

```
results (userid, taskid)
   ├── last_submission_id ──> submissions: the newest upload (may still be pending)
   └── best_submission_id ──> submissions: the accepted upload with the lowest score
```

Because the score, the log and the source are always read from the same row, the best score is
always shown and downloaded with the source that earned it.

### submissions

| Column            | Type        | Description |
|-------------------|-------------|-------------|
| id                | serial      | submission number (shown to users in error messages) |
| userid, taskid    |             | who and which task |
| file              | text        | the source; `NULL` after the retention removed it |
| time              | timestamptz | upload time (shown as "Submission time") |
| status            | varchar     | `queued`, `running`, `done` or `superseded` |
| result            | integer     | result code (below), set when `done` |
| score             | integer     | score of an accepted solution (lower is better), otherwise `NULL` |
| log               | text        | evaluation log shown to the user |
| attempts          | integer     | how many times an evaluator claimed it |
| claimed_by        | varchar     | evaluator (`host:pid`) holding the claim |
| lease_expires_at  | timestamptz | the claim is void after this time |
| started_at, finished_at | timestamptz | evaluation times |

Status changes:

- `queued`: waiting for an evaluator. A new upload of the same task while the previous one is
  still queued marks the previous one `superseded`; superseded submissions are never evaluated.
- `running`: claimed by an evaluator (`SELECT ... FOR UPDATE SKIP LOCKED`), so several evaluators
  never take the same submission. When the evaluator dies, the claim expires after
  `EVAL_LEASE_SECONDS` (default 900) and another evaluator takes the submission again; after
  3 attempts it is finished with result 99.
- `done`: the result, score, log and the `results` pointers are written in one transaction.

New uploads wake the evaluators up with `NOTIFY webeval_queue`; they also poll the queue every
`EVAL_POLL_SECONDS` (default 30).

### Result codes

| Code | Meaning |
|------|---------|
| -1   | pending: not stored, reported by the application for queued and running submissions |
| 0    | accepted |
| 1    | wrong result in a testcase |
| 2    | timeout or cycle limit |
| 3    | missing or invalid `#pragma cache:` line |
| 4    | `make` failed |
| 5    | assembly error |
| 99   | internal evaluator error |

The codes are defined in `webeval_common.queue.ResultCode`.

### results

| Column             | Description |
|--------------------|-------------|
| userid, taskid     | primary key |
| last_submission_id | the newest upload |
| best_submission_id | the best accepted submission; cleared by the admin actions "reset results" and "re-evaluate" |

### Retention

The evaluator removes the source and the log of submissions that are older than
`SOURCE_RETENTION_DAYS` (default 365, `0` keeps everything) and are neither the last nor the
best submission of their user and task. Their result, score and times are kept. It runs once an hour.

### submission_statistics

Number of uploads and the first and last upload time per user and task, kept up to date by the
`trigger_update_submission_statistics` trigger on `submissions` (also counts superseded uploads).

## Other tables

| Table      | Contents |
|------------|----------|
| users      | accounts; `password` and `email` are Argon2id hashes, `session_version` revokes sessions, SSO link columns, `hidden_from_scoreboard` (set in the admin panel) |
| tasks      | task id, name, task file name (in `TASKS_DIR`), availability and order |
| api_keys   | administrator API keys, stored as SHA-256 digests |
| app_settings | application-wide switches as JSON values by key, e.g. `submissions_disabled`; who changed them and when |
| rate_limits | rate limit counters of the web application, shared by its workers (an `UNLOGGED` table: a database crash only resets the limits) |
| evaluator_heartbeats | evaluator processes (`host:pid`): when they started and were last seen, how many submissions they evaluated; removed after a week without a sign of life |
| audit_log  | every state-changing request to the admin panel and the admin API: time, actor, action (route), target, request details and response status, client address |

The audit log stores form values longer than 200 characters only as their length and SHA-256
digest (task files, templates), so it does not keep copies of the edited files.

`app_settings` and `users.hidden_from_scoreboard` replace the files the old installation kept in
`web/config/` (`.submit.disable`, `filter/<username>`). They are imported once, at the first start
of the application after the upgrade, and the files are not read afterwards.

## Database users

- The application user (`DB_USER`) owns the tables and runs the migrations.
- The evaluator user (`EVAL_DB_USER`, `scripts/sql/eval_role.sql`) can only read `tasks`, read and
  update `submissions`, read and write `results`, and maintain `evaluator_heartbeats`.
