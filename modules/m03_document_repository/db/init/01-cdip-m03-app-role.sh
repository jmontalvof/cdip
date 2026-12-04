#!/bin/sh
# cdip-m03-db first-start initialisation (runs once, only when the data volume is empty).
# Creates the least-privilege application role and the module's own schema. The application role is not a
# superuser, cannot create databases or roles, and owns only the schema cdip_m03 (ARCH004: no other module may
# use it). Passwords come from Docker secrets and are never passed on a command line.
set -eu
psql -v ON_ERROR_STOP=1 --no-psqlrc --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
\set pw `cat /run/secrets/cdip_m03_db_app_password`
CREATE ROLE cdip_m03_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD :'pw';
REVOKE ALL ON DATABASE cdip_m03 FROM PUBLIC;
REVOKE ALL ON DATABASE postgres FROM PUBLIC;
REVOKE ALL ON DATABASE template1 FROM PUBLIC;
GRANT CONNECT ON DATABASE cdip_m03 TO cdip_m03_app;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
CREATE SCHEMA cdip_m03 AUTHORIZATION cdip_m03_app;
ALTER ROLE cdip_m03_app IN DATABASE cdip_m03 SET search_path = cdip_m03;
SQL
