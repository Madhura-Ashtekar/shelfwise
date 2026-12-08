import os

from alembic import context
from sqlalchemy import create_engine, pool

from app.config import normalize_db_url

# Migrations run as the schema owner, never as the API's restricted role.
url = normalize_db_url(os.environ["MIGRATION_DATABASE_URL"])


def run_migrations_online() -> None:
    engine = create_engine(url, poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=None)
        with context.begin_transaction():
            context.run_migrations()


run_migrations_online()
