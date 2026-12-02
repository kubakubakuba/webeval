-- Evaluator database role: reads the queue and task paths, writes results, nothing else
-- (no access to users, API keys or settings). Idempotent, the password is (re)set every run.
--
-- psql -v ON_ERROR_STOP=1 -v eval_user=... -v eval_password=... -v db_name=... -f eval_role.sql
-- Values are passed as psql variables and quoted by format()/psql, never pasted into the SQL.

SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', :'eval_user', :'eval_password')
	WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = :'eval_user') \gexec
SELECT format('ALTER ROLE %I LOGIN PASSWORD %L', :'eval_user', :'eval_password') \gexec

REVOKE ALL ON ALL TABLES IN SCHEMA public FROM :"eval_user";
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM :"eval_user";
GRANT CONNECT ON DATABASE :"db_name" TO :"eval_user";
GRANT USAGE ON SCHEMA public TO :"eval_user";
GRANT SELECT ON tasks TO :"eval_user";
GRANT SELECT, UPDATE ON submissions TO :"eval_user";
GRANT SELECT, INSERT, UPDATE ON results TO :"eval_user";
GRANT SELECT, INSERT, UPDATE, DELETE ON evaluator_heartbeats TO :"eval_user";
