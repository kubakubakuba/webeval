"""Alembic migrations and SQLAlchemy models."""

import uuid
from hashlib import sha256, sha512

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from conftest import ADMIN_URL
from webeval_common import migrate
from webeval_common.models import Base

pytestmark = pytest.mark.db


def test_models_match_migrated_schema(db_url):
	"""The models describe exactly the schema the migrations create."""
	engine = create_engine(db_url)
	with engine.connect() as conn:
		diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
	engine.dispose()
	assert diff == []


@pytest.fixture
def scratch_db(db_url):
	"""An empty database for migration tests."""
	admin = create_engine(make_url(ADMIN_URL), isolation_level="AUTOCOMMIT")
	name = f"webeval_mig_{uuid.uuid4().hex[:12]}"
	with admin.connect() as conn:
		conn.execute(text(f'CREATE DATABASE "{name}"'))
	engine = create_engine(make_url(ADMIN_URL).set(database=name))
	yield engine
	engine.dispose()
	with admin.connect() as conn:
		conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
	admin.dispose()


def test_security_revision_migrates_production_data(scratch_db):
	"""0002 on a database in the state production is in today (0001 + old-style data)."""
	import passwords

	with scratch_db.begin() as conn:
		migrate.upgrade(conn, "0001")
		old_password = sha512(("student-pass" + "s1").encode()).hexdigest()
		old_email = sha512(("student@example.com" + "s1").encode()).hexdigest()
		imported_email = sha512(("imported@example.com" + "s2").encode()).hexdigest()
		conn.execute(text("""
			INSERT INTO users (username, password, email, salt, verified, user_api_key) VALUES
				('student', :pw, :email, 's1', true, 'plain-user-key'),
				('imported', :imported, :imported, 's2', true, NULL)
		"""), dict(pw=old_password, email=old_email, imported=imported_email))
		admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'student'")).scalar()
		conn.execute(text("INSERT INTO api_keys (key, created_by) VALUES ('plain-admin-key', :id)"), dict(id=admin_id))

	with scratch_db.begin() as conn:
		migrate.upgrade(conn)
		student = conn.execute(text("SELECT * FROM users WHERE username = 'student'")).mappings().one()
		imported = conn.execute(text("SELECT * FROM users WHERE username = 'imported'")).mappings().one()
		api_key = conn.execute(text("SELECT key FROM api_keys")).scalar()

	# old hashes are wrapped in argon2id and still verify
	assert student["password"].startswith(passwords.LEGACY_PREFIX)
	assert passwords.verify_password(student["password"], "student-pass", "s1")[0]
	assert passwords.verify_email(student["email"], "student@example.com", "s1")[0]
	assert student["session_version"] == 0 and student["token_attempts"] == 0

	# the imported account cannot log in with its email address any more
	assert imported["password"] == "!"
	assert passwords.verify_email(imported["email"], "imported@example.com", "s2")[0]

	# API keys are stored hashed
	assert api_key == sha256(b"plain-admin-key").hexdigest()
	assert student["user_api_key"] == sha256(b"plain-user-key").hexdigest()


def test_downgrade_and_upgrade_again(scratch_db):
	with scratch_db.begin() as conn:
		migrate.upgrade(conn)
	with scratch_db.begin() as conn:
		from alembic import command
		command.downgrade(migrate.alembic_config(conn), "base")
	with scratch_db.begin() as conn:
		assert conn.execute(text("SELECT to_regclass('users')")).scalar() is None
		migrate.upgrade(conn)
		assert conn.execute(text("SELECT to_regclass('users')")).scalar() == "users"


@pytest.mark.parametrize("already_has_new_columns", [False, True])
def test_adopt_database_created_by_old_sql_files(scratch_db, already_has_new_columns):
	"""Production (old schema) and development databases (old schema + security columns) without Alembic."""
	import importlib
	baseline = importlib.import_module("webeval_common.migrations.versions.0001_baseline")

	with scratch_db.begin() as conn:
		conn.exec_driver_sql(baseline.SCHEMA)
		if already_has_new_columns:
			conn.exec_driver_sql("""
				ALTER TABLE users ADD COLUMN token_expires_at timestamp with time zone;
				ALTER TABLE users ADD COLUMN token_attempts integer NOT NULL DEFAULT 0;
				ALTER TABLE users ADD COLUMN session_version integer NOT NULL DEFAULT 0;
			""")

	with scratch_db.begin() as conn:
		assert "stamped" in migrate.adopt(conn)
		migrate.upgrade(conn)
		assert "already managed" in migrate.adopt(conn)
		diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
	assert diff == []


def test_adopt_refuses_unknown_database(scratch_db):
	with scratch_db.begin() as conn:
		conn.exec_driver_sql("CREATE TABLE something_else (id integer)")
	with scratch_db.begin() as conn, pytest.raises(SystemExit):
		migrate.adopt(conn)


def test_restoring_dumped_data_with_empty_search_path(scratch_db):
	"""pg_dump data files (backups, docker sample data) clear search_path; the triggers must still work."""
	with scratch_db.begin() as conn:
		migrate.upgrade(conn)
	with scratch_db.begin() as conn:
		conn.exec_driver_sql("SELECT pg_catalog.set_config('search_path', '', false)")
		user_id = conn.exec_driver_sql("""INSERT INTO public.users (username, password, email, salt)
			VALUES ('u', '!', 'e', '') RETURNING id""").scalar()
		conn.exec_driver_sql("INSERT INTO public.tasks (id, name, path, sequence) VALUES (1, 't', 't.toml', 1)")
		conn.exec_driver_sql(f"INSERT INTO public.submissions (userid, taskid, file) VALUES ('{user_id}', 1, 'x')")
		assert conn.exec_driver_sql("SELECT submission_count FROM public.submission_statistics").scalar() == 1


def test_results_are_converted_to_submission_records(scratch_db):
	"""0002 attaches the old results rows (sources and scores in one row) to submission rows."""
	with scratch_db.begin() as conn:
		migrate.upgrade(conn, "0001")
		conn.execute(text("""
			INSERT INTO users (id, username, password, email, salt) VALUES
				('00000000-0000-0000-0000-00000000000a', 'a', '!', 'a', ''),
				('00000000-0000-0000-0000-00000000000b', 'b', '!', 'b', '');
			INSERT INTO tasks (id, name, path, sequence) VALUES (1, 't1', 't1.toml', 1), (2, 't2', 't2.toml', 2);
		"""))
		a, b = "00000000-0000-0000-0000-00000000000a", "00000000-0000-0000-0000-00000000000b"
		subs = text("INSERT INTO submissions (userid, taskid, file, evaluated) VALUES (:u, :t, :f, :e) RETURNING id")
		a1_v1 = conn.execute(subs, dict(u=a, t=1, f="v1", e=True)).scalar()
		a1_v2 = conn.execute(subs, dict(u=a, t=1, f="v2", e=True)).scalar()
		a2_queued = conn.execute(subs, dict(u=a, t=2, f="p", e=False)).scalar()
		results = text("""INSERT INTO results (userid, taskid, result_file, last_source, best_source,
			score_last, score_best, result) VALUES (:u, :t, :log, :last, :best, :sl, :sb, :r)""")
		# evaluated, the best is an older submission
		conn.execute(results, dict(u=a, t=1, log="log v2", last="v2", best="v1", sl=50, sb=40, r=0))
		# pending, the best submission was deleted by the old schema
		conn.execute(results, dict(u=a, t=2, log=None, last="p", best="old", sl=None, sb=10, r=-1))
		# pending, but the queued submission was lost (crash between two commits)
		conn.execute(results, dict(u=b, t=1, log=None, last="lost", best=None, sl=None, sb=None, r=-1))
		# rejected, no submission rows
		conn.execute(results, dict(u=b, t=2, log="FAILED", last="bad", best=None, sl=0, sb=None, r=1))

	with scratch_db.begin() as conn:
		migrate.upgrade(conn)
		rows = conn.execute(text("""SELECT r.userid::text AS u, r.taskid AS t,
			l.id AS last_id, l.file AS last_file, l.status AS last_status, l.result AS last_result,
			l.score AS last_score, l.log AS last_log, b.id AS best_id, b.file AS best_file, b.score AS best_score
			FROM results r LEFT JOIN submissions l ON l.id = r.last_submission_id
			LEFT JOIN submissions b ON b.id = r.best_submission_id""")).mappings().fetchall()
		summary = {(r["u"], r["t"]): r for r in rows}
		stats = dict(conn.execute(text("SELECT userid::text || taskid, submission_count FROM submission_statistics")).fetchall())

	a1 = summary[(a, 1)]
	assert (a1["last_id"], a1["last_status"], a1["last_result"], a1["last_score"], a1["last_log"]) == (a1_v2, "done", 0, 50, "log v2")
	assert (a1["best_id"], a1["best_score"]) == (a1_v1, 40)

	a2 = summary[(a, 2)]
	assert (a2["last_id"], a2["last_status"]) == (a2_queued, "queued")
	assert (a2["best_file"], a2["best_score"]) == ("old", 10)

	b1 = summary[(b, 1)]
	assert (b1["last_file"], b1["last_status"]) == ("lost", "queued")	# evaluated again
	assert b1["best_id"] is None

	b2 = summary[(b, 2)]
	assert (b2["last_file"], b2["last_status"], b2["last_result"], b2["last_score"]) == ("bad", "done", 1, None)

	# rows created by the conversion are not counted as uploads
	assert stats == {a + "1": 2, a + "2": 1}
