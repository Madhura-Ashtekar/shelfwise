-- Database roles. Run once per cluster as a superuser, before migrations:
--   psql -v app_password='...' -f db/roles.sql
--
-- owner (postgres)  owns the schema, runs migrations and the seed script.
-- app_user          the API's login role. Not the table owner, so row-level security applies.
-- agent_role        a narrower role the API switches to (SET LOCAL ROLE) while executing
--                   planning-agent tool calls. It can read planning data and insert DRAFT
--                   purchase orders, nothing else.

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_user') THEN
    CREATE ROLE app_user LOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'agent_role') THEN
    CREATE ROLE agent_role NOLOGIN;
  END IF;
END
$$;

ALTER ROLE app_user WITH LOGIN PASSWORD :'app_password';
GRANT agent_role TO app_user;
