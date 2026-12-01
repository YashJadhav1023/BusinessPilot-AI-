-- Creates the two non-superuser roles BusinessPilot uses and the extensions the
-- migrations need. Run by the bootstrap superuser, once per database.
--
-- psql variables (pass with -v): db_name, migrator_user, migrator_password,
-- app_user, app_password. In Docker, 00-run-init.sh passes them from env vars.
--
-- Role split (hardening over the blueprint's single role):
--   migrator_user  owns the schema and runs Alembic. Not used at runtime.
--   app_user       runtime role for api/mcp/worker. DML only, cannot ALTER or
--                  DISABLE row-level security because it owns no tables.
-- Neither role is SUPERUSER or BYPASSRLS.

\set ON_ERROR_STOP on

SELECT format('CREATE ROLE %I LOGIN PASSWORD %L NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE',
              :'migrator_user', :'migrator_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'migrator_user')\gexec

SELECT format('CREATE ROLE %I LOGIN PASSWORD %L NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE',
              :'app_user', :'app_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'app_user')\gexec

-- Extensions are created here by the superuser so migrations never need it.
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS citext;

SELECT format('REVOKE ALL ON DATABASE %I FROM PUBLIC', :'db_name')\gexec
SELECT format('GRANT CONNECT ON DATABASE %I TO %I, %I', :'db_name', :'migrator_user', :'app_user')\gexec

REVOKE CREATE ON SCHEMA public FROM PUBLIC;
SELECT format('GRANT USAGE, CREATE ON SCHEMA public TO %I', :'migrator_user')\gexec
SELECT format('GRANT USAGE ON SCHEMA public TO %I', :'app_user')\gexec

-- Default privileges must name the role that CREATES the objects (FOR ROLE),
-- otherwise they only apply to objects the superuser creates.
SELECT format('ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO %I',
              :'migrator_user', :'app_user')\gexec
SELECT format('ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO %I',
              :'migrator_user', :'app_user')\gexec
SELECT format('ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public GRANT EXECUTE ON FUNCTIONS TO %I',
              :'migrator_user', :'app_user')\gexec
