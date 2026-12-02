"""Alembic environment. The database comes from (in order):
	- a connection passed in config.attributes["connection"] (tests, migrate.py),
	- sqlalchemy.url in the Alembic config,
	- the DB_* environment variables (webeval_common.database.url_from_env).
"""
from alembic import context
from sqlalchemy import create_engine, pool

from webeval_common.database import url_from_env
from webeval_common.models import Base

config = context.config
target_metadata = Base.metadata


def run_migrations_offline():
	context.configure(
		url=config.get_main_option("sqlalchemy.url") or url_from_env().render_as_string(hide_password=False),
		target_metadata=target_metadata,
		literal_binds=True,
		dialect_opts={"paramstyle": "named"},
	)
	with context.begin_transaction():
		context.run_migrations()


def run_migrations_online():
	connection = config.attributes.get("connection")
	if connection is not None:
		context.configure(connection=connection, target_metadata=target_metadata)
		with context.begin_transaction():
			context.run_migrations()
		return

	url = config.get_main_option("sqlalchemy.url") or url_from_env()
	engine = create_engine(url, poolclass=pool.NullPool)
	with engine.connect() as connection:
		context.configure(connection=connection, target_metadata=target_metadata)
		with context.begin_transaction():
			context.run_migrations()


if context.is_offline_mode():
	run_migrations_offline()
else:
	run_migrations_online()
