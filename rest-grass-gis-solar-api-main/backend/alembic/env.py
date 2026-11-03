from __future__ import annotations

from logging.config import fileConfig
import sys
from pathlib import Path

from alembic import context
from sqlalchemy import create_engine, pool
import sqlalchemy as sa

# Ensure the repository root is on sys.path so backend.app is importable.
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app.config import settings
from backend.app.models.models import Base 

config = context.config
config.set_main_option("sqlalchemy.url", settings.SQLALCHEMY_DATABASE_URL)

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata
VERSION_TABLE_SCHEMA = "models"

def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode."""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        include_schemas=True,
        version_table_schema=VERSION_TABLE_SCHEMA,
        compare_type=True,
        compare_server_default=True,
    )
    with context.begin_transaction():
        context.run_migrations()

def run_migrations_online() -> None:
    connectable = create_engine(
        config.get_main_option("sqlalchemy.url"),
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        # Step 1: Force schema creation
        connection.execute(sa.text(f"CREATE SCHEMA IF NOT EXISTS {VERSION_TABLE_SCHEMA}"))
        connection.commit()

        # Step 2: Configure with Filter
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            include_schemas=True,
            version_table_schema=VERSION_TABLE_SCHEMA,
            compare_type=True,
            # This filter tells Alembic to ONLY look at the 'models' schema
            # and ignore everything else like 'tiger', 'topology', or 'public'
            include_object=lambda obj, name, type_, reflected, compare_to: 
                not (type_ == "schema" and name not in [VERSION_TABLE_SCHEMA]) and
                (not reflected or obj.schema == VERSION_TABLE_SCHEMA),
        )

        with context.begin_transaction():
            print(f"Applying migrations to schema: {VERSION_TABLE_SCHEMA}...")
            context.run_migrations()
        
        connection.commit()
        print("Migration successful and committed.")

# --- CRITICAL: CALL THE FUNCTIONS ---
if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
