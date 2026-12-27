-- Runs once when the local database is first created (Docker or scripts/local_services.sh).
-- Creates the test database and enables pgvector in both.
CREATE EXTENSION IF NOT EXISTS vector;
CREATE DATABASE ledgerlens_test OWNER ledgerlens;
\connect ledgerlens_test
CREATE EXTENSION IF NOT EXISTS vector;
