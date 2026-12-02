"""Administrator API keys (admin API); only their sha256 digests are stored."""

import secrets
from typing import Optional

from sqlalchemy import delete, func, select, update

from store.users import hash_api_key
from webeval_common import database
from webeval_common.models import ApiKey, User


def create(created_by, description=None) -> str:
	"""Create a key and return it in plain text: it cannot be shown again."""
	api_key = secrets.token_urlsafe(48)
	with database.transaction() as s:
		s.add(ApiKey(key=hash_api_key(api_key), created_by=str(created_by), description=description))
	return api_key


def all_keys() -> list[tuple[ApiKey, str]]:
	"""(key, creator's username), newest first."""
	with database.transaction() as s:
		return [tuple(r) for r in s.execute(select(ApiKey, User.username)
			.join(User, User.id == ApiKey.created_by).order_by(ApiKey.created_at.desc()))]


def verify(api_key) -> Optional[ApiKey]:
	"""The active key matching api_key (its last use is recorded). A key works only while the
	administrator who created it is still an administrator (and not banned)."""
	with database.transaction() as s:
		key = s.scalar(select(ApiKey).join(User, User.id == ApiKey.created_by)
			.where(ApiKey.key == hash_api_key(api_key), ApiKey.active.is_(True),
				User.admin.is_(True), User.verified.is_(True)))
		if key is not None:
			s.execute(update(ApiKey).where(ApiKey.id == key.id).values(last_used=func.now()))
		return key


def remove(key_id):
	with database.transaction() as s:
		s.execute(delete(ApiKey).where(ApiKey.id == key_id))


def toggle(key_id):
	with database.transaction() as s:
		s.execute(update(ApiKey).where(ApiKey.id == key_id).values(active=~ApiKey.active))


def describe(key_id, description):
	with database.transaction() as s:
		s.execute(update(ApiKey).where(ApiKey.id == key_id).values(description=description))
