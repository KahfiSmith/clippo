from alembic import context
from sqlalchemy import URL

from clippo.db import Base, open_engine
from clippo.storage import Settings

settings = Settings.from_env()


def run():
    if context.is_offline_mode():
        context.configure(
            url=URL.create("sqlite", database=str(settings.root / "clippo.db")),
            target_metadata=Base.metadata,
            literal_binds=True,
        )
        with context.begin_transaction():
            context.run_migrations()
        return

    settings.prepare()
    with open_engine(settings).connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata)
        with context.begin_transaction():
            context.run_migrations()


run()
