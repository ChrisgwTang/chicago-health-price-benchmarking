-- =============================================================================
-- One-time admin setup for the SERVE layer. Run ONCE as ACCOUNTADMIN, BEFORE the
-- first build_serve.sql. Re-runnable: every statement is IF NOT EXISTS / GRANT.
--
-- 1. Creates HEALTH_PRICE.SERVE and hands it to HP_TEAM, so the team role can run
--    build_serve.sql (HP_TEAM has no CREATE SCHEMA on the database).
-- 2. Creates HP_SERVE_READER, a read-only role for the Streamlit app and the MCP
--    server: it can read HEALTH_PRICE.SERVE and nothing else (no MART, no STAGING,
--    no writes). Future grants cover tables that build_serve.sql re-creates later
--    (it also uses COPY GRANTS).
-- =============================================================================
USE ROLE ACCOUNTADMIN;

-- 1. Schema owned by the team role
CREATE SCHEMA IF NOT EXISTS HEALTH_PRICE.SERVE
  COMMENT = 'Platinum: pre-aggregated benchmarks for the app and MCP server (warehouse/build_serve.sql)';
GRANT OWNERSHIP ON SCHEMA HEALTH_PRICE.SERVE TO ROLE HP_TEAM COPY CURRENT GRANTS;

-- 2. Read-only role
CREATE ROLE IF NOT EXISTS HP_SERVE_READER
  COMMENT = 'Read-only access to HEALTH_PRICE.SERVE for the Streamlit app and MCP server';

GRANT USAGE ON WAREHOUSE HP_XS                             TO ROLE HP_SERVE_READER;
GRANT USAGE ON DATABASE HEALTH_PRICE                       TO ROLE HP_SERVE_READER;
GRANT USAGE ON SCHEMA HEALTH_PRICE.SERVE                   TO ROLE HP_SERVE_READER;
GRANT SELECT ON ALL TABLES IN SCHEMA HEALTH_PRICE.SERVE    TO ROLE HP_SERVE_READER;
GRANT SELECT ON FUTURE TABLES IN SCHEMA HEALTH_PRICE.SERVE TO ROLE HP_SERVE_READER;

-- Role hierarchy: let SYSADMIN see what the role sees
GRANT ROLE HP_SERVE_READER TO ROLE SYSADMIN;

-- Give the role to whoever runs the app / MCP server (replace the user name):
-- GRANT ROLE HP_SERVE_READER TO USER <snowflake_user>;
-- Then set SNOWFLAKE_SERVE_ROLE=HP_SERVE_READER in that person's .env.

-- Checks: SERVE owned by HP_TEAM; reader has USAGE on HP_XS / HEALTH_PRICE / SERVE
-- and SELECT on SERVE tables only
SHOW SCHEMAS LIKE 'SERVE' IN DATABASE HEALTH_PRICE;
SHOW GRANTS TO ROLE HP_SERVE_READER;
