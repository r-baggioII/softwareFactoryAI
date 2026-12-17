-- Runs once, when the postgres volume is first created.
-- The sfai role is local-only: the port is bound to 127.0.0.1.
CREATE ROLE sfai LOGIN PASSWORD 'sfai';
CREATE DATABASE sfai OWNER sfai;
CREATE DATABASE sfai_test OWNER sfai;
CREATE DATABASE langfuse;
CREATE DATABASE litellm;
\connect sfai
CREATE EXTENSION IF NOT EXISTS vector;
\connect sfai_test
CREATE EXTENSION IF NOT EXISTS vector;
