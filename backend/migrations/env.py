"""Alembic environment. The URL is Settings().database_url unless one was already
set on the Alembic config (tests do this). A schema chosen through the URL's
search_path option is honoured because nothing here qualifies table names."""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

import app.auth.models  # noqa: F401  (registers the auth tables on Base.metadata)
import app.banners.models  # noqa: F401  (registers the banners table)
import app.jobs.models  # noqa: F401  (registers the jobs table)
import app.my_voices.models  # noqa: F401  (registers the cloned_voices table)
import app.payments.models  # noqa: F401  (registers payment_orders and webhook_events)
import app.scripts.models  # noqa: F401  (registers the scripts table)
import app.templates.models  # noqa: F401  (registers the templates table)
import app.wallet.models  # noqa: F401  (registers wallets and ledger_entries)
import app.youtube.models  # noqa: F401  (registers youtube_jobs and youtube_schedules)
from app.core.config import Settings
from app.core.database import Base

config = context.config
if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name, disable_existing_loggers=False)

if not config.get_main_option("sqlalchemy.url"):
    config.set_main_option("sqlalchemy.url", Settings().database_url.replace("%", "%%"))

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()
        connection.commit()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
