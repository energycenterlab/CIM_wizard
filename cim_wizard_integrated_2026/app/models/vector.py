"""
Vector data models for CIM Wizard Integrated
Uses cim_vector schema
"""

from sqlalchemy import Column, String, Integer, Float, Boolean, DateTime, ForeignKey, JSON, BigInteger, Text, func, ForeignKeyConstraint
from sqlalchemy.dialects.postgresql import UUID, ARRAY
from sqlalchemy.orm import relationship
from geoalchemy2 import Geometry
from app.db.database import Base


class ProjectScenario(Base):
    """Project scenario model"""
    __tablename__ = 'cim_wizard_project_scenario'
    __table_args__ = {'schema': 'cim_vector'}
    
    # Primary keys
    project_id = Column(String(100), primary_key=True)
    scenario_id = Column(String(100), primary_key=True)
    
    # Project information
    project_name = Column(String(255))
    scenario_name = Column(String(255))
    
    # Spatial data
    project_boundary = Column(Geometry('POLYGON', srid=4326), nullable=True)
    project_center = Column(Geometry('POINT', srid=4326), nullable=True)
    project_zoom = Column(Integer, default=15)
    project_crs = Column(Integer, default=4326)
    census_boundary = Column(Geometry('MULTIPOLYGON', srid=4326), nullable=True)
    
    # Grid link (nullable FK to cim_network.network_scenarios)
    grid_id = Column(UUID(as_uuid=True), nullable=True)
    
    # True once assign_pv has run for this project-scenario
    pv_assigned = Column(Boolean, nullable=False, default=False)
    
    # Metadata
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    
    # Relationships
    # Note: All relationships removed due to missing foreign key constraints in database schema


class Building(Base):
    """Building model - uses cim_wizard_building table with UUID primary key"""
    __tablename__ = 'cim_wizard_building'
    __table_args__ = {'schema': 'cim_vector'}
    
    # Primary key (UUID)
    building_id = Column(String(100), primary_key=True)  # UUID stored as string
    lod = Column(Integer, default=0, nullable=False)
    
    # Spatial data
    building_geometry = Column(Geometry('GEOMETRY', srid=4326), nullable=False, index=True)
    building_geometry_source = Column(String(50), nullable=False)
    
    # Census link
    census_id = Column(BigInteger, nullable=True, index=True)
    
    # Terrain and naming
    z_value = Column(Float, nullable=True)
    building_name = Column(String(100), nullable=True)
    
    # Deprecated: superseded by BuildingProperties.pv, which is scenario-aware.
    # No longer written by the PV calculator; see
    # cim-database/migrations/pv_scenario_assignment.sql
    pv_ids = Column(ARRAY(UUID(as_uuid=True)), default=list)
    
    # LoD 1.2 data
    building_surfaces_lod12 = Column(JSON, nullable=True)
    
    # Metadata
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class BuildingProperties(Base):
    """Building properties model - uses cim_wizard_building_properties table"""
    __tablename__ = 'cim_wizard_building_properties'
    __table_args__ = {'schema': 'cim_vector'}
    
    # Composite primary key
    scenario_id = Column(String(100), primary_key=True)  # UUID stored as string
    building_id = Column(String(100), primary_key=True)  # UUID stored as string
    lod = Column(Integer, default=0, primary_key=True)
    
    # Project reference
    project_id = Column(String(100), nullable=False)
    
    # Physical properties
    height = Column(Float, nullable=True)
    area = Column(Float, nullable=True)
    volume = Column(Float, nullable=True)
    number_of_floors = Column(Float, nullable=True)
    
    # Building characteristics
    type = Column(String(50), nullable=True)  # Building type (residential, commercial, etc.)
    envelope_efficiency = Column(String(20), nullable=True)  # "low" | "medium" | "high"
    fmu_file = Column(String(255), nullable=True)  # FMU file path or identifier
    const_period_census = Column(String(10), nullable=True)
    const_year = Column(Integer, nullable=True)
    const_tabula = Column(String(15), nullable=True)  # Note: lowercase in actual table
    tabula_type = Column(String(50), nullable=True)  # e.g. IT.RES.TABULA_5
    
    # Demographics
    n_people = Column(Integer, nullable=True)
    n_family = Column(Integer, nullable=True)
    
    # PV polygons matched to this building footprint (offset spatial join).
    # NULL when no PV was matched.
    pv = Column(ARRAY(UUID(as_uuid=True)), nullable=True)
    
    # Metadata
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class GridBus(Base):
    """Grid bus model"""
    __tablename__ = 'grid_bus'
    __table_args__ = {'schema': 'cim_vector'}
    
    # Primary key
    id = Column(Integer, primary_key=True, autoincrement=True)
    
    # Identification
    network_id = Column(String(100))
    bus_id = Column(Integer)
    
    # Foreign keys
    project_id = Column(String(100), nullable=True)
    scenario_id = Column(String(100), nullable=True)
    
    # Spatial and properties
    geometry = Column(Geometry('POINT', srid=4326), nullable=True, index=True)
    name = Column(String(255), nullable=True)
    voltage_kv = Column(Float, nullable=True)
    zone = Column(String(50), nullable=True)
    in_service = Column(Boolean, default=True)
    
    # Metadata
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    
    # Relationships
    # Note: project_scenario relationship removed due to missing foreign key constraints


class GridLine(Base):
    """Grid line model"""
    __tablename__ = 'grid_line'
    __table_args__ = {'schema': 'cim_vector'}
    
    # Primary key
    id = Column(Integer, primary_key=True, autoincrement=True)
    
    # Identification
    network_id = Column(String(100))
    line_id = Column(Integer)
    
    # Foreign keys
    project_id = Column(String(100), nullable=True)
    scenario_id = Column(String(100), nullable=True)
    
    # Spatial and properties
    geometry = Column(Geometry('LINESTRING', srid=4326), nullable=True, index=True)
    name = Column(String(255), nullable=True)
    from_bus = Column(Integer)
    to_bus = Column(Integer)
    length_km = Column(Float, nullable=True)
    max_loading_percent = Column(Float, nullable=True)
    
    # Metadata
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    
    # Relationships
    # Note: project_scenario relationship removed due to missing foreign key constraints


class PV(Base):
    """PV-suitable roof polygon.

    ``source`` says where it comes from: ``cim_solar`` (a GRASS r.sun city
    run, ``run_id``; tilt, azimuth and clear-sky irradiation filled) or
    ``legacy_pv_wgs84`` (digitised from Torino roofprints, so the geometry
    overhangs the footprint). See PvGeneratorCalculator and
    cim-database/migrations/pv_from_cim_solar.sql.

    ``scenario_id`` lists every scenario that has claimed this polygon, and is
    NULL while the polygon is unused.  The building link lives on
    ``BuildingProperties.pv``, which is keyed per scenario.
    """
    __tablename__ = 'pv'
    __table_args__ = {'schema': 'cim_vector'}

    pv_id = Column(UUID(as_uuid=True), primary_key=True)
    scenario_id = Column(ARRAY(UUID(as_uuid=True)), nullable=True)

    fid = Column(BigInteger, nullable=True)
    slope = Column(Float, nullable=True)
    num = Column(Float, nullable=True)
    area_reale = Column(Float, nullable=True)
    number = Column(Integer, nullable=True)
    s = Column(Float, nullable=True)
    index_righ = Column(BigInteger, nullable=True)
    id_pod = Column(Float, nullable=True)

    # Source and cim_solar attributes (cim-database/migrations/pv_from_cim_solar.sql)
    source = Column(String(40), nullable=True)            # cim_solar | legacy_pv_wgs84
    run_id = Column(Text, nullable=True)                  # cim_solar.pv_run.run_id
    tile = Column(Text, nullable=True)
    suitable_area_id = Column(Integer, nullable=True)
    source_building_id = Column(BigInteger, nullable=True)  # project building_id (CityGML b_<id>)
    roof_type = Column(String(8), nullable=True)          # pitched | flat
    area_m2 = Column(Float, nullable=True)                # horizontal area
    area_inclined_m2 = Column(Float, nullable=True)       # area along the roof slope
    tilt_deg = Column(Float, nullable=True)
    azimuth_deg = Column(Float, nullable=True)            # compass, 180 = south
    clearsky_kwh_m2_yr = Column(Float, nullable=True)     # per m2 of sloped roof
    clearsky_kwh_yr = Column(Float, nullable=True)
    clearsky_kwh_m2_month = Column(ARRAY(Float), nullable=True)  # Jan..Dec
    clearsky_kwh_month = Column(ARRAY(Float), nullable=True)     # Jan..Dec

    pv_geometry = Column(Geometry('MULTIPOLYGON', srid=4326), nullable=False, index=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class Alberate(Base):
    """Comune di Torino street tree / planting place.

    One point per planting place. Geometry is EPSG:4326. The GiST index
    ``alberate_geometry_idx`` is created with the table, not by the ORM.
    """
    __tablename__ = 'alberate'
    __table_args__ = {'schema': 'cim_vector'}

    id_posto_pianta = Column(Text, primary_key=True)
    num_posto_pianta = Column(Text, nullable=True)
    descr_ambito = Column(Text, nullable=True)
    descr_specie = Column(Text, nullable=True)
    descr_eta = Column(Text, nullable=True)
    diametro_fusto = Column(Float, nullable=True)
    altezza = Column(Float, nullable=True)
    descr_pavimentazione = Column(Text, nullable=True)
    descr_posiz_posto_pianta = Column(Text, nullable=True)
    descr_stato_posto_pianta = Column(Text, nullable=True)
    id_pianta = Column(Text, nullable=True)
    altezza_impalcato = Column(Float, nullable=True)
    diametro_medio_chioma = Column(Float, nullable=True)
    geometry = Column(Geometry('POINT', srid=4326), nullable=False)