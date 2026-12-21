import os

# Set before sfai_api is imported; the same values as apps/api/tests/conftest.py.
os.environ["SFAI_ENVIRONMENT"] = "test"
os.environ["SFAI_DATABASE_URL"] = os.environ.get(
    "SFAI_TEST_DATABASE_URL", "postgresql+psycopg://sfai:sfai@127.0.0.1:15432/sfai_test"
)
os.environ["SFAI_JWT_SECRET"] = "test-secret-that-is-at-least-32-chars"
