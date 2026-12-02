-- Application database role (owns the tables, runs the migrations) and what the migrations need
-- from the superuser. Idempotent, the password is (re)set every run.
--
-- psql -v ON_ERROR_STOP=1 -v app_user=... -v app_password=... -v db_name=... -f app_role.sql

SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', :'app_user', :'app_password')
	WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = :'app_user') \gexec
SELECT format('ALTER ROLE %I LOGIN PASSWORD %L', :'app_user', :'app_password') \gexec

GRANT ALL PRIVILEGES ON DATABASE :"db_name" TO :"app_user";
GRANT ALL PRIVILEGES ON SCHEMA public TO :"app_user";
-- UUID primary keys; created here because extensions may need the superuser (PostgreSQL < 13)
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
