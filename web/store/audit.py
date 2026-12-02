"""Audit log of administrative actions."""

from sqlalchemy import select

from webeval_common import database
from webeval_common.models import AuditLog


def record(action, actor_id=None, actor=None, target=None, details=None, ip=None):
	with database.transaction() as s:
		s.add(AuditLog(action=action, actor_id=actor_id, actor=actor,
			target=None if target is None else str(target), details=details, ip=ip))


def recent(limit=200, action=None, actor=None) -> list[AuditLog]:
	query = select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)
	if action:
		query = query.where(AuditLog.action == action)
	if actor:
		query = query.where(AuditLog.actor == actor)
	with database.transaction() as s:
		return list(s.scalars(query))
