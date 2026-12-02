"""Batch import of user accounts from CSV rows (admin panel)."""

import secrets

from sqlalchemy import func, select

import passwords
from webeval_common import database
from webeval_common.models import User

FLAGS = ("can_submit", "can_change_display_name", "can_access_api_keys")
MAX_LENGTH = 255


def validate(rows) -> list[str]:
	"""Error messages for the rows (dicts from the CSV); empty when everything can be imported."""
	errors = []
	emails = [r.get("email", "").strip().lower() for r in rows]
	usernames = [r.get("username", "").strip().lower() for r in rows]
	if len(emails) != len(set(emails)):
		errors.append("Duplicate emails found in CSV file")
	if len(usernames) != len(set(usernames)):
		errors.append("Duplicate usernames found in CSV file")

	with database.transaction() as s:
		existing = {u.lower() for u in s.scalars(select(User.username).where(func.lower(User.username).in_(usernames)))}

	for line, row in enumerate(rows, start=1):
		prefix = f"Line {line}"
		email = row.get("email", "").strip()
		username = row.get("username", "").strip()
		if not email:
			errors.append(f"{prefix}: Email is required")
		elif "@" not in email or "." not in email:
			errors.append(f"{prefix}: Invalid email format: {email}")
		if not username:
			errors.append(f"{prefix}: Username is required")
		elif len(username) < 3:
			errors.append(f"{prefix}: Username must be at least 3 characters: {username}")
		elif username.lower() in existing:
			errors.append(f"{prefix}: Username already exists: {username}")
		visibility = row.get("visibility", "0").strip()
		if visibility not in ("0", "1", "2", "3"):
			errors.append(f"{prefix}: Visibility must be 0-3 (0=Public, 1=Organization, 2=Group, 3=Private), got: {visibility}")
		for flag in FLAGS:
			if row.get(flag, "1").strip() not in ("0", "1"):
				errors.append(f"{prefix}: {flag} must be 0 or 1, got: {row.get(flag)}")
		# the columns are varchar(255)
		for key, value in row.items():
			if isinstance(value, str) and len(value.strip()) > MAX_LENGTH:
				errors.append(f"{prefix}: {key} is longer than {MAX_LENGTH} characters")
	# emails are stored as salted hashes, duplicates of existing accounts cannot be detected
	return errors


def import_users(rows) -> tuple[list[dict], list[str]]:
	"""Create the accounts, all or none. Returns (imported users, errors).

	Accounts get no usable password ('!'): the users set one with the password reset, or log in
	with SSO when sso_username is given (SSO-only account)."""
	errors = validate(rows)
	if errors:
		return [], errors

	imported = []
	with database.transaction() as s:
		for row in rows:
			def text(key):
				return row.get(key, "").strip() or None

			flags = {flag: row.get(flag, "1").strip() == "1" for flag in FLAGS}
			# only restrictions are stored, everything is allowed by default
			user_settings = {k: False for k in ("can_change_display_name", "can_access_api_keys") if not flags[k]}
			sso_username = text("sso_username")
			user = User(
				username=row["username"].strip(),
				email=passwords.hash_email(row["email"].strip()),
				password="" if sso_username else "!",
				salt="",
				token=secrets.token_hex(16),
				verified=True,
				display_name=text("display_name"),
				country=text("country"),
				organization=text("organization"),
				group=text("group"),
				visibility=int(row.get("visibility", "0").strip()),
				can_submit=flags["can_submit"],
				settings=user_settings or None,
				sso_provider="ctu_fel" if sso_username else None,
				sso_identifier=sso_username,
				sso_linked_at=func.now() if sso_username else None,
				password_login_enabled=not sso_username,
			)
			s.add(user)
			s.flush()
			imported.append({
				"id": user.id, "username": user.username, "email": row["email"].strip(),
				"display_name": user.display_name, "country": user.country,
				"organization": user.organization, "group": user.group,
				"visibility": str(user.visibility),
				**{flag: "1" if flags[flag] else "0" for flag in FLAGS},
				"sso_username": sso_username or "",
			})
	return imported, []
