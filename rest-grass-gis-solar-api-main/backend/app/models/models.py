from datetime import datetime, timezone
from sqlalchemy import Column, Integer, String, Text, TIMESTAMP, DateTime, func, ForeignKey, Boolean, Index, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB  
from backend.app.database import Base

# -------------------- USERS --------------------
class User(Base):
    __tablename__ = "users"
    __table_args__ = {"schema": "models"}

    id = Column(Integer, primary_key=True, index=True)
    actinia_username = Column(String, unique=True, nullable=False)
    role = Column(String, nullable=False)                # Actinia role: superadmin/admin/user/guest
    group = Column("group", String, nullable=False)    
    full_name = Column(String, nullable=True)
    email = Column(String, unique=True, nullable=True)
    preferences = Column(JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb"),)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

# -------------------- SESSIONS --------------------
class Session(Base):
    __tablename__ = "sessions"
    __table_args__ = {"schema": "models"}

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("models.users.id", ondelete="CASCADE"), nullable=False)
    refresh_token = Column(Text, nullable=False)
    expires_at = Column(TIMESTAMP(timezone=True), nullable=False)
    device_info = Column(String(255))
    ip_address = Column(String(45))
    is_active = Column(Boolean, default=True, nullable=False)
    last_used_at = Column(TIMESTAMP(timezone=True))
    revoked_at = Column(TIMESTAMP(timezone=True))
    revoke_reason = Column(String(255))
    created_at = Column(TIMESTAMP(timezone=True), default=datetime.now(timezone.utc))

# -------------------- FILES --------------------
class File(Base):
    __tablename__ = "files"
    __table_args__ = {"schema": "models"}

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("models.users.id", ondelete="CASCADE"), nullable=False, index=True)
    filename = Column(String(255), nullable=False)
    file_path = Column(String(255), nullable=False)
    file_type = Column(String(50))
    validation_status = Column(String(50))
    projection_epsg = Column(Integer)
    validation_error = Column(Text)
    created_at = Column(TIMESTAMP(timezone=True), default=datetime.now(timezone.utc))

# -------------------- JOBS --------------------
class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        Index("ix_models_jobs_user_created_at", "user_id", "created_at"),
        {"schema": "models"},
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("models.users.id", ondelete="CASCADE"), nullable=False)
    job_type = Column(String(50), nullable=False)
    status = Column(String(50), nullable=False)
    error_message = Column(Text)
    created_at = Column(TIMESTAMP(timezone=True), default=datetime.now(timezone.utc))
    parameters = Column(JSONB)

# -------------------- RESULTS --------------------
class Result(Base):
    __tablename__ = "results"
    __table_args__ = (
        UniqueConstraint("job_id", "file_path", name="uq_models_results_job_file_path"),
        Index("ix_models_results_user_created_at", "user_id", "created_at"),
        {"schema": "models"},
    )

    id = Column(Integer, primary_key=True, index=True)
    job_id = Column(Integer, ForeignKey("models.jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("models.users.id", ondelete="CASCADE"), nullable=False)
    result_name = Column(String(255), nullable=False)
    result_type = Column(String(50), nullable=False)
    result_format = Column(String(50), nullable=False)
    file_path = Column(Text, nullable=False)
    created_at = Column(TIMESTAMP(timezone=True), default=datetime.now(timezone.utc))
