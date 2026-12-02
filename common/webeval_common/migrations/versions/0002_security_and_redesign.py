"""Everything since the baseline, deployed together (not yet in production).

- password reset codes expire and count failed attempts
- session_version: sessions can be revoked (ban, password reset, "log out of all devices")
- accounts imported from CSV had sha512(email + salt) as their password: made unusable
- API keys are stored as sha256 hex digests
- remaining sha512 password and email hashes are wrapped in argon2id ("legacy$" prefix,
  upgraded to plain argon2id by web/passwords.py on the next login or reset)
- trigger functions get a fixed search_path (restoring pg_dump data files failed in them)
- every submission row is the authoritative record of one upload: source, queue state (status,
  lease), result code, score, log and timestamps. results only points to the last and the best
  submission of a user and task; the best-score trigger, which paired scores with the wrong source,
  and the results timestamp trigger are dropped. Existing results are converted (see _backfill_results).
- app_settings (global switches such as "submissions disabled", formerly files in web/config),
  users.hidden_from_scoreboard (formerly web/config/filter/<username>), audit_log of admin actions,
  evaluator_heartbeats (evaluator processes and when they were last alive), rate_limits (counters of
  the web application's rate limits, shared by its workers)

Until the first deployment, further schema changes are added here instead of new revisions.
Every step is idempotent, so it also applies to databases created by the old SQL schema files.

Revision ID: 0002
Revises: 0001
"""
import re

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

SHA512_HEX = re.compile(r"^[0-9a-f]{128}$")
LEGACY_PREFIX = "legacy$"


def upgrade():
	# IF NOT EXISTS: development databases created from the old SQL files may already have them
	op.execute("""
		ALTER TABLE users ADD COLUMN IF NOT EXISTS token_expires_at timestamp with time zone;
		ALTER TABLE users ADD COLUMN IF NOT EXISTS token_attempts integer NOT NULL DEFAULT 0;
		ALTER TABLE users ADD COLUMN IF NOT EXISTS session_version integer NOT NULL DEFAULT 0;
	""")

	# imported accounts: the email hash worked as the password, they must use the password reset
	op.execute("UPDATE users SET password = '!' WHERE password <> '' AND password = email")

	# API keys as sha256 digests; existing plaintext keys keep working
	op.execute(r"UPDATE api_keys SET key = encode(sha256(key::bytea), 'hex') WHERE key !~ '^[0-9a-f]{64}$'")
	op.execute(r"""UPDATE users SET user_api_key = encode(sha256(user_api_key::bytea), 'hex')
		WHERE user_api_key IS NOT NULL AND user_api_key !~ '^[0-9a-f]{64}$'""")

	# trigger functions name their tables without a schema; pg_dump data files (backups, sample data)
	# run with an empty search_path, which made every restored submission fail in the trigger
	op.execute("""
		ALTER FUNCTION update_submission_statistics() SET search_path = public;
	""")

	_wrap_sha512_hashes()
	_submissions_as_records()

	op.execute("""
		ALTER TABLE users ADD COLUMN IF NOT EXISTS hidden_from_scoreboard boolean NOT NULL DEFAULT false;

		CREATE TABLE IF NOT EXISTS app_settings (
			key varchar(64) PRIMARY KEY,
			value jsonb NOT NULL,
			updated_at timestamp with time zone NOT NULL DEFAULT now(),
			updated_by uuid REFERENCES users(id) ON DELETE SET NULL
		);

		CREATE TABLE IF NOT EXISTS audit_log (
			id bigserial PRIMARY KEY,
			"time" timestamp with time zone NOT NULL DEFAULT now(),
			actor_id uuid REFERENCES users(id) ON DELETE SET NULL,
			actor varchar(255),
			action varchar(64) NOT NULL,
			target text,
			details jsonb,
			ip varchar(64)
		);
		CREATE INDEX IF NOT EXISTS idx_audit_log_time ON audit_log ("time");

		-- rate limit counters shared by all web workers (web/ratelimit_storage.py); losing them in a
		-- crash only resets the limits
		CREATE UNLOGGED TABLE IF NOT EXISTS rate_limits (
			key varchar(255) PRIMARY KEY,
			count integer NOT NULL,
			expires_at timestamp with time zone NOT NULL
		);

		CREATE TABLE IF NOT EXISTS evaluator_heartbeats (
			worker varchar(255) PRIMARY KEY,
			started_at timestamp with time zone NOT NULL DEFAULT now(),
			last_seen timestamp with time zone NOT NULL DEFAULT now(),
			jobs_done integer NOT NULL DEFAULT 0
		);
	""")


def _wrap_sha512_hashes():
	"""Protect every remaining sha512 hash with argon2id right away (needs argon2-cffi, web environment)."""
	conn = op.get_bind()
	users = conn.execute(sa.text("SELECT id, password, email FROM users")).fetchall()
	legacy = [u for u in users if SHA512_HEX.match(u.password or "") or SHA512_HEX.match(u.email or "")]
	if not legacy:
		return

	from argon2 import PasswordHasher
	ph = PasswordHasher()

	def wrap(value):
		return LEGACY_PREFIX + ph.hash(value) if value and SHA512_HEX.match(value) else value

	update = sa.text("UPDATE users SET password = :password, email = :email WHERE id = :id")
	for user in legacy:
		conn.execute(update, {"id": user.id, "password": wrap(user.password), "email": wrap(user.email)})


RESULT_CODES = (0, 1, 2, 3, 4, 5, 99)	# webeval_common.queue.ResultCode, without "pending" (-1)


def _column_exists(table, column):
	return op.get_bind().execute(sa.text("""SELECT 1 FROM information_schema.columns
		WHERE table_schema = current_schema() AND table_name = :t AND column_name = :c"""),
		{"t": table, "c": column}).scalar() is not None


def _submissions_as_records():
	if _column_exists("submissions", "status"):
		return

	op.execute("""
		ALTER TABLE submissions
			ADD COLUMN status varchar(16) NOT NULL DEFAULT 'queued',
			ADD COLUMN result integer,
			ADD COLUMN score integer,
			ADD COLUMN log text,
			ADD COLUMN attempts integer NOT NULL DEFAULT 0,
			ADD COLUMN claimed_by varchar(255),
			ADD COLUMN lease_expires_at timestamp with time zone,
			ADD COLUMN started_at timestamp with time zone,
			ADD COLUMN finished_at timestamp with time zone,
			ALTER COLUMN file DROP NOT NULL,
			ADD CONSTRAINT ck_submissions_status CHECK (status IN ('queued', 'running', 'done', 'superseded'));

		UPDATE submissions SET status = CASE WHEN evaluated THEN 'done' ELSE 'queued' END;
		-- the old submit replaced the pending submission, keep only the newest one queued anyway
		UPDATE submissions s SET status = 'superseded' WHERE status = 'queued' AND EXISTS (
			SELECT FROM submissions n WHERE n.userid = s.userid AND n.taskid = s.taskid AND n.status = 'queued' AND n.id > s.id);

		ALTER TABLE results
			ADD COLUMN last_submission_id integer REFERENCES submissions(id) ON DELETE SET NULL,
			ADD COLUMN best_submission_id integer REFERENCES submissions(id) ON DELETE SET NULL;

		-- statistics missing for submissions restored from a data-only dump (triggers did not run)
		INSERT INTO submission_statistics (userid, taskid, submission_count, first_submission_time, last_submission_time)
			SELECT userid, taskid, count(*), min("time"), max("time") FROM submissions GROUP BY userid, taskid
			ON CONFLICT DO NOTHING;
	""")

	# rows created by the conversion are not uploads, they must not count in the statistics
	op.execute("ALTER TABLE submissions DISABLE TRIGGER trigger_update_submission_statistics")
	_backfill_results()
	op.execute("ALTER TABLE submissions ENABLE TRIGGER trigger_update_submission_statistics")

	op.execute("""
		DROP TRIGGER IF EXISTS trigger_update_best_score ON results;
		DROP TRIGGER IF EXISTS trigger_update_results_timestamp ON results;
		DROP FUNCTION IF EXISTS update_best_score();
		DROP FUNCTION IF EXISTS update_timestamp();

		ALTER TABLE results
			DROP COLUMN result_file, DROP COLUMN last_source, DROP COLUMN best_source,
			DROP COLUMN score_last, DROP COLUMN score_best, DROP COLUMN "time", DROP COLUMN result;

		DROP INDEX IF EXISTS idx_submissions_evaluated;
		ALTER TABLE submissions DROP COLUMN evaluated;
		CREATE INDEX idx_submissions_user_task ON submissions (userid, taskid, id);
		CREATE INDEX idx_submissions_queue ON submissions (id) WHERE status IN ('queued', 'running');
	""")


def _backfill_results():
	"""Attach every results row's last and best evaluation to a submission row.

	The old rows only kept the sources, so the submission is found by its source (the newest one
	without a result yet); when none exists (old schema deleted evaluated submissions) it is created.
	A pending result whose submission was lost is queued again."""
	conn = op.get_bind()

	def scalar(sql, **params):
		return conn.execute(sa.text(sql), params).scalar()

	def find(user, task, source, exclude=None):
		return scalar("""SELECT id FROM submissions WHERE userid = :u AND taskid = :t AND status = 'done'
			AND result IS NULL AND file = :f AND id IS DISTINCT FROM :x ORDER BY id DESC LIMIT 1""",
			u=user, t=task, f=source, x=exclude)

	def create(user, task, source, status, time):
		return scalar("""INSERT INTO submissions (userid, taskid, file, status, "time")
			VALUES (:u, :t, :f, :s, coalesce(:time, now())) RETURNING id""",
			u=user, t=task, f=source, s=status, time=time)

	def record(sub_id, result, score, log, finished):
		conn.execute(sa.text("""UPDATE submissions SET result = :r, score = :sc, log = :l, finished_at = :fin
			WHERE id = :id"""), dict(id=sub_id, r=result, sc=score, l=log, fin=finished))

	rows = conn.execute(sa.text("""SELECT userid, taskid, result_file, last_source, best_source, score_last,
		score_best, "time", result FROM results""")).mappings().fetchall()
	for r in rows:
		user, task = r["userid"], r["taskid"]
		last_id = best_id = None

		if r["result"] == -1:
			last_id = scalar("""SELECT id FROM submissions WHERE userid = :u AND taskid = :t AND status = 'queued'
				ORDER BY id DESC LIMIT 1""", u=user, t=task)
			if last_id is None and r["last_source"] is not None:
				last_id = create(user, task, r["last_source"], "queued", r["time"])
		elif r["last_source"] is not None:
			last_id = find(user, task, r["last_source"]) or create(user, task, r["last_source"], "done", r["time"])
			if r["result"] in RESULT_CODES:
				record(last_id, r["result"], r["score_last"] if r["result"] == 0 else None, r["result_file"], r["time"])

		if r["score_best"] is not None and r["score_best"] > 0 and r["best_source"] is not None:
			if (r["result"] == 0 and r["score_last"] == r["score_best"] and r["last_source"] == r["best_source"]
					and last_id is not None):
				best_id = last_id
			else:
				best_id = find(user, task, r["best_source"], exclude=last_id) or create(user, task, r["best_source"], "done", r["time"])
				record(best_id, 0, r["score_best"], None, None)

		conn.execute(sa.text("""UPDATE results SET last_submission_id = :l, best_submission_id = :b
			WHERE userid = :u AND taskid = :t"""), dict(l=last_id, b=best_id, u=user, t=task))


def _submissions_as_records_downgrade():
	op.execute("""
		ALTER TABLE results
			ADD COLUMN result_file text, ADD COLUMN last_source text, ADD COLUMN best_source text,
			ADD COLUMN score_last integer, ADD COLUMN score_best integer,
			ADD COLUMN "time" timestamp with time zone, ADD COLUMN result integer;
		UPDATE results r SET last_source = s.file, result_file = s.log, score_last = s.score, "time" = s."time",
			result = CASE WHEN s.status IN ('queued', 'running') THEN -1 ELSE s.result END
			FROM submissions s WHERE s.id = r.last_submission_id;
		UPDATE results r SET best_source = s.file, score_best = s.score
			FROM submissions s WHERE s.id = r.best_submission_id;
		ALTER TABLE results DROP COLUMN last_submission_id, DROP COLUMN best_submission_id;

		DROP INDEX IF EXISTS idx_submissions_user_task;
		DROP INDEX IF EXISTS idx_submissions_queue;
		ALTER TABLE submissions ADD COLUMN evaluated boolean NOT NULL DEFAULT false;
		UPDATE submissions SET evaluated = status NOT IN ('queued', 'running');
		UPDATE submissions SET file = '' WHERE file IS NULL;
		ALTER TABLE submissions
			DROP CONSTRAINT ck_submissions_status,
			DROP COLUMN status, DROP COLUMN result, DROP COLUMN score, DROP COLUMN log, DROP COLUMN attempts,
			DROP COLUMN claimed_by, DROP COLUMN lease_expires_at, DROP COLUMN started_at, DROP COLUMN finished_at,
			ALTER COLUMN file SET NOT NULL;
		CREATE INDEX idx_submissions_evaluated ON submissions(evaluated);

		CREATE FUNCTION update_best_score() RETURNS TRIGGER AS $$
		BEGIN
			IF NEW.score_last IS NOT NULL AND NEW.score_last > 0 THEN
				IF NEW.score_best IS NULL OR NEW.score_best < 0 OR NEW.score_last < NEW.score_best THEN
					NEW.score_best := NEW.score_last;
					NEW.best_source := NEW.last_source;
				END IF;
			END IF;
			RETURN NEW;
		END;
		$$ LANGUAGE plpgsql;
		CREATE TRIGGER trigger_update_best_score BEFORE INSERT OR UPDATE ON results
			FOR EACH ROW EXECUTE FUNCTION update_best_score();

		CREATE FUNCTION update_timestamp() RETURNS TRIGGER AS $$
		BEGIN
			NEW."time" := NOW();
			RETURN NEW;
		END;
		$$ LANGUAGE plpgsql;
		CREATE TRIGGER trigger_update_results_timestamp BEFORE UPDATE ON results
			FOR EACH ROW EXECUTE FUNCTION update_timestamp();
	""")


def downgrade():
	# hashes cannot be unwrapped, submissions purged by the retention keep an empty source
	op.execute("""
		DROP TABLE IF EXISTS evaluator_heartbeats;
		DROP TABLE IF EXISTS rate_limits;
		DROP TABLE IF EXISTS audit_log;
		DROP TABLE IF EXISTS app_settings;
		ALTER TABLE users DROP COLUMN IF EXISTS hidden_from_scoreboard;
	""")
	_submissions_as_records_downgrade()
	op.execute("ALTER FUNCTION update_submission_statistics() RESET search_path")
	op.drop_column("users", "session_version")
	op.drop_column("users", "token_attempts")
	op.drop_column("users", "token_expires_at")
