#!/bin/sh
# cdip-pg first-start initialisation (runs once, only on an empty data volume). ADR-021.
# One database and one least-privilege role per module (M04, M05, M07, M14). No role can connect to another
# module's database; none is superuser. pgvector is enabled only in M05's database. Passwords come from Docker
# secrets and never appear on a command line.
set -eu
for m in m04 m05 m07 m14; do
  psql -v ON_ERROR_STOP=1 --no-psqlrc --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<SQL
\set pw \`cat /run/secrets/cdip_${m}_db_password\`
CREATE ROLE cdip_${m}_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD :'pw';
CREATE DATABASE cdip_${m} OWNER cdip_${m}_app;
REVOKE ALL ON DATABASE cdip_${m} FROM PUBLIC;
GRANT CONNECT ON DATABASE cdip_${m} TO cdip_${m}_app;
SQL
  psql -v ON_ERROR_STOP=1 --no-psqlrc --username "$POSTGRES_USER" --dbname "cdip_${m}" <<SQL
REVOKE ALL ON SCHEMA public FROM PUBLIC;
CREATE SCHEMA cdip_${m} AUTHORIZATION cdip_${m}_app;
ALTER ROLE cdip_${m}_app IN DATABASE cdip_${m} SET search_path = cdip_${m};
SQL
done
psql -v ON_ERROR_STOP=1 --no-psqlrc --username "$POSTGRES_USER" --dbname cdip_m05 -c "CREATE EXTENSION IF NOT EXISTS vector SCHEMA cdip_m05;"
psql -v ON_ERROR_STOP=1 --no-psqlrc --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" -c "REVOKE ALL ON DATABASE postgres FROM PUBLIC; REVOKE ALL ON DATABASE template1 FROM PUBLIC;"
