"""Database migrations (Alembic) for WebEval.

	python -m webeval_common.migrate [--env-file .env] upgrade [REVISION]   (default: head)
	python -m webeval_common.migrate [--env-file .env] current
	python -m webeval_common.migrate [--env-file .env] adopt                (existing database without Alembic)
	python -m webeval_common.migrate [--env-file .env] stamp REVISION
	python -m webeval_common.migrate [--env-file .env] check                (models == migrated schema?)
	python -m webeval_common.migrate [--env-file .env] downgrade REVISION
	python -m webeval_common.migrate history
	python -m webeval_common.migrate revision -m "message"                 (development)

The database is taken from the DB_* environment variables (see webeval_common.database), which
--env-file loads first. Run as the database user that owns the tables (DB_USER).
"""

import argparse
import sys

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import inspect

SCRIPT_LOCATION = "webeval_common:migrations"


def alembic_config(connection=None) -> Config:
	config = Config()
	config.set_main_option("script_location", SCRIPT_LOCATION)
	if connection is not None:
		config.attributes["connection"] = connection
	return config


def upgrade(connection=None, revision="head"):
	command.upgrade(alembic_config(connection), revision)


def adopt(connection):
	"""Put a database created by the old SQL schema files under Alembic: it is stamped as the
	baseline (0001), the following revisions are idempotent and bring it to head on upgrade.

	Returns a message; does nothing for an empty database or one already managed by Alembic."""
	if MigrationContext.configure(connection).get_current_revision() is not None:
		return "already managed by Alembic, nothing to do"
	tables = set(inspect(connection).get_table_names())
	if not tables:
		return "empty database, nothing to adopt (upgrade creates the schema)"
	missing = {"users", "tasks", "submissions", "results", "api_keys", "submission_statistics"} - tables
	if missing:
		raise SystemExit(f"refusing to adopt: tables missing from the baseline schema: {', '.join(sorted(missing))}")
	command.stamp(alembic_config(connection), "0001")
	return "stamped as baseline 0001, run upgrade next"


def main(argv=None):
	parser = argparse.ArgumentParser(prog="python -m webeval_common.migrate", description=__doc__,
		formatter_class=argparse.RawDescriptionHelpFormatter)
	parser.add_argument("--env-file", help="load DB_* variables from this .env file first")
	sub = parser.add_subparsers(dest="command", required=True)

	p = sub.add_parser("upgrade"); p.add_argument("revision", nargs="?", default="head")
	p = sub.add_parser("downgrade"); p.add_argument("revision")
	p = sub.add_parser("stamp"); p.add_argument("revision")
	sub.add_parser("adopt")
	sub.add_parser("current")
	sub.add_parser("history")
	sub.add_parser("check")
	p = sub.add_parser("revision"); p.add_argument("-m", "--message", required=True)

	args = parser.parse_args(argv)

	if args.env_file:
		from dotenv import load_dotenv
		if not load_dotenv(args.env_file):
			parser.error(f"cannot read {args.env_file}")

	config = alembic_config()
	if args.command == "upgrade":
		command.upgrade(config, args.revision)
	elif args.command == "downgrade":
		command.downgrade(config, args.revision)
	elif args.command == "stamp":
		command.stamp(config, args.revision)
	elif args.command == "adopt":
		from webeval_common import database
		with database.get_engine().begin() as connection:
			print(adopt(connection))
	elif args.command == "current":
		command.current(config, verbose=True)
	elif args.command == "history":
		command.history(config)
	elif args.command == "check":
		command.check(config)
	elif args.command == "revision":
		command.revision(config, message=args.message, autogenerate=True)
	return 0


if __name__ == "__main__":
	sys.exit(main())
