"""Wrap all remaining sha512 password and email hashes in argon2id.

The stored value becomes "legacy$" + argon2id(old_sha512_hex), so every account is protected
immediately; web/passwords.py upgrades it to a plain argon2id hash on the next login / reset.
Idempotent: only rows that still hold a bare sha512 hex digest are changed.

Run after scripts/migrations/001_security_fixes.sql, with the web environment, e.g.:
	cd web && /opt/web-venv/bin/python ../scripts/migrate_password_hashes.py
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'web'))

import db
import passwords


def wrap(value):
	if value and passwords.SHA512_HEX.match(value):
		return passwords.LEGACY_PREFIX + passwords.ph.hash(value)
	return value


def main():
	(conn, cursor) = db.connect()
	cursor.execute("SELECT id, password, email FROM users")
	users = cursor.fetchall()

	changed = 0
	for user_id, password, email in users:
		# never keep a password that is the email hash (see 001_security_fixes.sql)
		new_password = '!' if password and password == email else wrap(password)
		new_email = wrap(email)

		if (new_password, new_email) != (password, email):
			cursor.execute("UPDATE users SET password = %s, email = %s WHERE id = %s", (new_password, new_email, user_id))
			changed += 1
			if changed % 100 == 0:
				conn.commit()
				print(f"  {changed} users migrated...")

	conn.commit()
	cursor.close()
	conn.close()
	print(f"[OK] {changed} of {len(users)} users migrated to argon2id")


if __name__ == "__main__":
	main()
