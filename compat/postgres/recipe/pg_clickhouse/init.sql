-- Every database the oracle creates is copied from template1, so each one
-- starts with the extension and a foreign server for the ClickHouse
-- container, as an application database would. All three sides get this, so
-- their catalogs start the same; only side b creates foreign tables.
\c template1
-- The extension gets a schema of its own: an application that drops and
-- recreates the public schema (Prisma's tests do) keeps the server.
CREATE SCHEMA compat_ext;
CREATE EXTENSION IF NOT EXISTS pg_clickhouse SCHEMA compat_ext;
CREATE SERVER compat_ch FOREIGN DATA WRAPPER clickhouse_fdw
       OPTIONS (driver 'binary', host 'pg_clickhouse_ch', port '9000');
CREATE USER MAPPING FOR PUBLIC SERVER compat_ch OPTIONS (user 'default', password 'compat');
-- The corpus creates tables as roles of its own.
GRANT USAGE ON FOREIGN SERVER compat_ch TO PUBLIC;
