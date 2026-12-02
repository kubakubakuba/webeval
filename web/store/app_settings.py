"""Global switches of the application, stored in the database (shared by all workers and hosts)."""

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert

from webeval_common import database
from webeval_common.models import AppSetting

SUBMISSIONS_DISABLED = "submissions_disabled"


def get(key, default=None):
	with database.transaction() as s:
		setting = s.get(AppSetting, key)
		return default if setting is None else setting.value


def put(key, value, user_id=None):
	with database.transaction() as s:
		s.execute(insert(AppSetting).values(key=key, value=value, updated_by=user_id)
			.on_conflict_do_update(index_elements=[AppSetting.key],
				set_={"value": value, "updated_at": func.now(), "updated_by": user_id}))


LEGACY_IMPORTED = "legacy_config_imported"


def import_legacy_config(config_dir):
	"""Take over the files that held these settings before (once): CONFIG_DIR/.submit.disable and
	CONFIG_DIR/filter/<username> (users hidden from the scoreboards)."""
	import os
	from sqlalchemy import update
	from webeval_common.models import User

	if get(LEGACY_IMPORTED):
		return
	switch = os.path.join(config_dir, ".submit.disable")
	if os.path.isfile(switch):
		with open(switch) as f:
			put(SUBMISSIONS_DISABLED, f.read().strip() == "true")
	filter_dir = os.path.join(config_dir, "filter")
	if os.path.isdir(filter_dir):
		hidden = [name for name in os.listdir(filter_dir) if os.path.isfile(os.path.join(filter_dir, name))]
		if hidden:
			with database.transaction() as s:
				s.execute(update(User).where(User.username.in_(hidden)).values(hidden_from_scoreboard=True))
	put(LEGACY_IMPORTED, True)
