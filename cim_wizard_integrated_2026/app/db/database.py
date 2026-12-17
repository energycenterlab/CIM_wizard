"""
Database configuration for CIM Wizard Integrated
Uses PostgreSQL with PostGIS + TimescaleDB extensions
Manages schemas: cim_vector, cim_census, cim_raster, cim_network, outputs
"""

from sqlalchemy import create_engine, text
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker
from app.core.settings import settings
import os

# Force correct database URL
DATABASE_URL = os.getenv('DATABASE_URL', 'postgresql://cim_wizard_user:cim_wizard_password@localhost:15432/cim_wizard_integrated')

# Debug: Print the database URL being used
print(f"Using database URL: {DATABASE_URL}")

# Create SQLAlchemy engine
engine = create_engine(
    DATABASE_URL,
    echo=settings.SHOW_SQL_QUERIES,  # Use settings for SQL query logging
    pool_pre_ping=settings.POOL_PRE_PING,
    pool_size=settings.POOL_SIZE,
    max_overflow=settings.MAX_OVERFLOW,
    pool_recycle=settings.POOL_RECYCLE
)

# Create session factory
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

# Create base class for models
Base = declarative_base()


# Dependency to get database session
def get_db():
    """Get database session for dependency injection"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def create_all_schemas():
    """Create all required database schemas and extensions"""
    with engine.connect() as connection:
        # Create extensions
        # Possible errors: Extension already exists, insufficient privileges
        connection.execute(text("CREATE EXTENSION IF NOT EXISTS postgis"))
        connection.execute(text("CREATE EXTENSION IF NOT EXISTS postgis_topology"))
        connection.execute(text("CREATE EXTENSION IF NOT EXISTS postgis_raster"))
        connection.execute(text("CREATE EXTENSION IF NOT EXISTS \"uuid-ossp\""))
        connection.execute(text("CREATE EXTENSION IF NOT EXISTS timescaledb"))
        
        # Create schemas for different services
        schemas = ['cim_vector', 'cim_census', 'cim_raster', 'cim_network', 'outputs']
        for schema in schemas:
            # Possible errors: Schema already exists, insufficient privileges
            connection.execute(text(f"CREATE SCHEMA IF NOT EXISTS {schema}"))
        
        connection.commit()
        print(f"Created schemas: {', '.join(schemas)}")


# Lookup indexes for the 3DCityDB tables, also declared in app/models/citydb.py.
# create_all() builds indexes only for tables it creates, so existing databases get
# them here. CONCURRENTLY keeps the tables usable while an index is being built.
CITYDB_INDEXES = {
    "idx_genericattrib_cityobject_attrname": "citydb.cityobject_genericattrib (cityobject_id, attrname)",
    "idx_thematic_surface_building": "citydb.thematic_surface (building_id)",
    "idx_surface_geometry_cityobject": "citydb.surface_geometry (cityobject_id)",
}


def ensure_citydb_indexes():
    """Create missing 3DCityDB lookup indexes; never raises (startup must not fail on it)."""
    import time
    try:
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            for name, target in CITYDB_INDEXES.items():
                valid = connection.execute(text(
                    "SELECT i.indisvalid FROM pg_index i "
                    "JOIN pg_class c ON c.oid = i.indexrelid "
                    "JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = 'citydb' AND c.relname = :name"
                ), {"name": name}).scalar()
                if valid:
                    continue
                if valid is False:  # left invalid by an interrupted CONCURRENTLY build
                    connection.execute(text(f"DROP INDEX CONCURRENTLY IF EXISTS citydb.{name}"))
                started = time.time()
                print(f"Creating index citydb.{name} ...")
                connection.execute(text(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} ON {target}"))
                print(f"Created index citydb.{name} in {time.time() - started:.1f}s")
    except Exception as e:
        print(f"ensure_citydb_indexes failed (queries still work, only slower): {e}")


def get_census_db():
    """Get database session specifically for census operations"""
    # This could be configured to use a different connection if needed
    return get_db()


def get_raster_db():
    """Get database session specifically for raster operations"""
    # This could be configured to use a different connection if needed
    return get_db()


def get_vector_db():
    """Get database session specifically for vector operations"""
    # This could be configured to use a different connection if needed
    return get_db()