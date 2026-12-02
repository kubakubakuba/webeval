"""SQLAlchemy models of the WebEval database.

The schema itself is owned by the Alembic migrations (webeval_common/migrations); these models
must describe the same schema. tests/test_schema.py fails when they drift apart.
Triggers and their functions live in the migrations only.
"""

from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, Boolean, CheckConstraint, ForeignKey, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
	pass


TZ = TIMESTAMP(timezone=True)


class User(Base):
	__tablename__ = "users"
	__table_args__ = (
		UniqueConstraint("email"),
		UniqueConstraint("username"),
		Index("idx_users_sso", "sso_provider", "sso_identifier"),
	)

	id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, server_default=text("uuid_generate_v4()"))
	# Argon2id hash with its own salt (see web/passwords.py); salt is only used by legacy hashes
	email: Mapped[str] = mapped_column(String(255))
	password: Mapped[str] = mapped_column(String(255))
	salt: Mapped[str] = mapped_column(String(255))
	# registration / reset code; '_banned_' marks a banned account
	token: Mapped[Optional[str]] = mapped_column(String(255))
	token_expires_at: Mapped[Optional[datetime]] = mapped_column(TZ)
	token_attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))
	session_version: Mapped[int] = mapped_column(Integer, server_default=text("0"))
	verified: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
	username: Mapped[str] = mapped_column(String(255))
	admin: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
	display_name: Mapped[Optional[str]] = mapped_column(String(255))
	country: Mapped[Optional[str]] = mapped_column(String(255))
	organization: Mapped[Optional[str]] = mapped_column(String(255))
	group: Mapped[Optional[str]] = mapped_column("group", String(255))
	visibility: Mapped[int] = mapped_column(Integer, server_default=text("0"))
	can_submit: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
	# sha256 hex digest of the user's API key
	user_api_key: Mapped[Optional[str]] = mapped_column(String(64))
	user_api_key_expiry: Mapped[Optional[datetime]] = mapped_column(TZ)
	settings: Mapped[Optional[dict]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
	sso_provider: Mapped[Optional[str]] = mapped_column(String(50), comment="SSO provider name (e.g., ctu_fel)")
	sso_identifier: Mapped[Optional[str]] = mapped_column(String(255), comment="Unique identifier from SSO provider (e.g., preferred_username)")
	sso_linked_at: Mapped[Optional[datetime]] = mapped_column(TZ, comment="Timestamp when SSO was linked to this account")
	password_login_enabled: Mapped[bool] = mapped_column(
		Boolean, server_default=text("true"),
		comment="Whether password-based login is allowed (false for SSO-only accounts)")
	hidden_from_scoreboard: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))

	BANNED_TOKEN = "_banned_"

	@property
	def banned(self) -> bool:
		return not self.verified and self.token == self.BANNED_TOKEN

	def setting(self, key, default=None):
		"""A value of the per-user settings (JSON): editor_theme, can_change_display_name, ..."""
		return (self.settings or {}).get(key, default)


class Task(Base):
	__tablename__ = "tasks"
	__table_args__ = (
		UniqueConstraint("name"),
		UniqueConstraint("path"),
	)

	id: Mapped[int] = mapped_column(Integer, primary_key=True)
	name: Mapped[str] = mapped_column(String(255))
	path: Mapped[str] = mapped_column(String(255))
	available: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
	sequence: Mapped[int] = mapped_column(Integer)


class Submission(Base):
	"""One upload: its source and, once evaluated, its result (see webeval_common.queue).

	status: queued -> running (claimed by an evaluator until lease_expires_at) -> done;
	superseded when a newer upload of the same task arrived before the evaluation started."""
	__tablename__ = "submissions"
	__table_args__ = (
		CheckConstraint("status IN ('queued', 'running', 'done', 'superseded')", name="ck_submissions_status"),
		Index("idx_submissions_userid", "userid"),
		Index("idx_submissions_taskid", "taskid"),
		Index("idx_submissions_user_task", "userid", "taskid", "id"),
		Index("idx_submissions_queue", "id", postgresql_where=text("status IN ('queued', 'running')")),
	)

	id: Mapped[int] = mapped_column(Integer, primary_key=True)
	userid: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("users.id", ondelete="CASCADE"))
	taskid: Mapped[int] = mapped_column(Integer, ForeignKey("tasks.id", ondelete="CASCADE"))
	# the source; NULL once removed by the retention (webeval_common.queue.purge_old_sources)
	file: Mapped[Optional[str]] = mapped_column(Text)
	# upload time
	time: Mapped[datetime] = mapped_column("time", TZ, server_default=text("now()"))
	status: Mapped[str] = mapped_column(String(16), server_default=text("'queued'::character varying"))
	# webeval_common.queue.ResultCode; score only for accepted solutions (lower is better)
	result: Mapped[Optional[int]] = mapped_column(Integer)
	score: Mapped[Optional[int]] = mapped_column(Integer)
	log: Mapped[Optional[str]] = mapped_column(Text)
	attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))
	claimed_by: Mapped[Optional[str]] = mapped_column(String(255))
	lease_expires_at: Mapped[Optional[datetime]] = mapped_column(TZ)
	started_at: Mapped[Optional[datetime]] = mapped_column(TZ)
	finished_at: Mapped[Optional[datetime]] = mapped_column(TZ)

	@property
	def pending(self) -> bool:
		return self.status in ("queued", "running")


class Result(Base):
	"""The last and the best submission of a user for a task (one row per user and task)."""
	__tablename__ = "results"
	__table_args__ = (
		Index("idx_results_userid", "userid"),
		Index("idx_results_taskid", "taskid"),
	)

	userid: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
	taskid: Mapped[int] = mapped_column(Integer, ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True)
	last_submission_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("submissions.id", ondelete="SET NULL"))
	best_submission_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("submissions.id", ondelete="SET NULL"))


class SubmissionStatistics(Base):
	"""Maintained by the trigger_update_submission_statistics trigger on submissions."""
	__tablename__ = "submission_statistics"
	__table_args__ = (
		Index("idx_submission_statistics_userid", "userid"),
		Index("idx_submission_statistics_taskid", "taskid"),
	)

	userid: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
	taskid: Mapped[int] = mapped_column(Integer, ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True)
	submission_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
	first_submission_time: Mapped[Optional[datetime]] = mapped_column(TZ)
	last_submission_time: Mapped[Optional[datetime]] = mapped_column(TZ)


class ApiKey(Base):
	"""Admin API keys, stored as sha256 hex digests."""
	__tablename__ = "api_keys"
	__table_args__ = (
		UniqueConstraint("key"),
		Index("idx_api_keys_key", "key"),
		Index("idx_api_keys_active", "active"),
	)

	id: Mapped[int] = mapped_column(Integer, primary_key=True)
	key: Mapped[str] = mapped_column(String(64))
	created_by: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("users.id", ondelete="CASCADE"))
	created_at: Mapped[datetime] = mapped_column(TZ, server_default=text("now()"))
	last_used: Mapped[Optional[datetime]] = mapped_column(TZ)
	description: Mapped[Optional[str]] = mapped_column(String(255))
	active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))


class AppSetting(Base):
	"""Global switches changed in the admin panel (see web/store/app_settings.py)."""
	__tablename__ = "app_settings"

	key: Mapped[str] = mapped_column(String(64), primary_key=True)
	value: Mapped[object] = mapped_column(JSONB)
	updated_at: Mapped[datetime] = mapped_column(TZ, server_default=text("now()"))
	updated_by: Mapped[Optional[str]] = mapped_column(UUID(as_uuid=False), ForeignKey("users.id", ondelete="SET NULL"))


class RateLimit(Base):
	"""Rate limit counters of the web application, shared by all its workers (fixed windows)."""
	__tablename__ = "rate_limits"
	__table_args__ = {"prefixes": ["UNLOGGED"]}

	key: Mapped[str] = mapped_column(String(255), primary_key=True)
	count: Mapped[int] = mapped_column(Integer)
	expires_at: Mapped[datetime] = mapped_column(TZ)


class EvaluatorHeartbeat(Base):
	"""Evaluator processes and when they were last alive (webeval_common.queue.heartbeat)."""
	__tablename__ = "evaluator_heartbeats"

	worker: Mapped[str] = mapped_column(String(255), primary_key=True)
	started_at: Mapped[datetime] = mapped_column(TZ, server_default=text("now()"))
	last_seen: Mapped[datetime] = mapped_column(TZ, server_default=text("now()"))
	jobs_done: Mapped[int] = mapped_column(Integer, server_default=text("0"))


class AuditLog(Base):
	"""Administrative actions (who, what, when, from where)."""
	__tablename__ = "audit_log"
	__table_args__ = (
		Index("idx_audit_log_time", "time"),
	)

	id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
	time: Mapped[datetime] = mapped_column("time", TZ, server_default=text("now()"))
	actor_id: Mapped[Optional[str]] = mapped_column(UUID(as_uuid=False), ForeignKey("users.id", ondelete="SET NULL"))
	# the username at the time of the action (kept when the account is deleted)
	actor: Mapped[Optional[str]] = mapped_column(String(255))
	action: Mapped[str] = mapped_column(String(64))
	target: Mapped[Optional[str]] = mapped_column(Text)
	details: Mapped[Optional[dict]] = mapped_column(JSONB)
	ip: Mapped[Optional[str]] = mapped_column(String(64))
