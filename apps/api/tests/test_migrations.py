from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sfai_api.db import Base, get_engine


def test_migrations_match_the_models(client) -> None:
    with get_engine().connect() as connection:
        assert compare_metadata(MigrationContext.configure(connection), Base.metadata) == []
