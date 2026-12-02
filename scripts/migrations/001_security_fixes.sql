-- Security fixes (2026): password reset code expiry, revocable sessions, imported accounts
-- without a usable password, hashed API keys.
-- Idempotent, safe to run repeatedly. Run BEFORE scripts/migrate_password_hashes.py.

ALTER TABLE users ADD COLUMN IF NOT EXISTS token_expires_at timestamp with time zone;
ALTER TABLE users ADD COLUMN IF NOT EXISTS token_attempts integer NOT NULL DEFAULT 0;

-- Sessions are signed cookies; every session stores the user's session_version at login and is
-- dropped once it differs. Bumped on ban, password reset and "log out of all devices".
ALTER TABLE users ADD COLUMN IF NOT EXISTS session_version integer NOT NULL DEFAULT 0;

-- Accounts created by the CSV import had password = sha512(email + salt), so the email
-- address worked as the password. They get an unusable password and must use the reset.
UPDATE users SET password = '!' WHERE password <> '' AND password = email;

-- API keys are stored as sha256 hex digests; existing plaintext keys keep working after hashing.
UPDATE api_keys SET key = encode(sha256(key::bytea), 'hex') WHERE key !~ '^[0-9a-f]{64}$';
UPDATE users SET user_api_key = encode(sha256(user_api_key::bytea), 'hex')
	WHERE user_api_key IS NOT NULL AND user_api_key !~ '^[0-9a-f]{64}$';
