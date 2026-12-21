#!/usr/bin/env bash
# Adds missing local settings to .env. Existing values are never changed or printed.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
touch .env
chmod 600 .env
# Make sure the file ends in a newline before appending.
[ -s .env ] && [ -n "$(tail -c1 .env)" ] && echo >> .env

add() { grep -q "^$1=" .env || { printf '%s=%s\n' "$1" "$2" >> .env; echo "added $1"; }; }
hex() { openssl rand -hex "$1"; }

add POSTGRES_PASSWORD "$(hex 24)"
add REDIS_PASSWORD "$(hex 24)"
add CLICKHOUSE_PASSWORD "$(hex 24)"
add MINIO_ROOT_PASSWORD "$(hex 24)"
add LANGFUSE_SALT "$(hex 24)"
add LANGFUSE_ENCRYPTION_KEY "$(hex 32)"
add LANGFUSE_NEXTAUTH_SECRET "$(hex 32)"
add LANGFUSE_PUBLIC_KEY "pk-lf-$(hex 16)"
add LANGFUSE_SECRET_KEY "sk-lf-$(hex 16)"
add LANGFUSE_USER_PASSWORD "$(hex 12)"
add LITELLM_MASTER_KEY "sk-$(hex 24)"
add LITELLM_SALT_KEY "sk-$(hex 24)"
add SFAI_JWT_SECRET "$(hex 32)"
add SFAI_GIT_PROXY_ADMIN_TOKEN "$(hex 32)"
add SFAI_A2A_TOKEN "$(hex 32)"
add SFAI_MCP_TOKEN_SECRET "$(hex 32)"
add KEYCLOAK_ADMIN_PASSWORD "$(hex 16)"
add SFAI_KEYCLOAK_DEMO_PASSWORD "$(hex 8)"
add LIVEKIT_API_KEY "sfai$(hex 6)"
add LIVEKIT_API_SECRET "$(hex 32)"
add SFAI_VOICE_TOKEN_SECRET "$(hex 32)"
add SFAI_DATABASE_URL "postgresql+psycopg://sfai:sfai@127.0.0.1:15432/sfai"
add SFAI_LANGFUSE_HOST "http://127.0.0.1:13000"
add SFAI_LANGFUSE_PUBLIC_KEY "$(grep '^LANGFUSE_PUBLIC_KEY=' .env | cut -d= -f2-)"
add SFAI_LANGFUSE_SECRET_KEY "$(grep '^LANGFUSE_SECRET_KEY=' .env | cut -d= -f2-)"

if ! grep -q '^GEMINI_API_KEY=.' .env; then
  echo "Still missing: add GEMINI_API_KEY=... to .env (Google AI Studio)" >&2
  exit 1
fi
