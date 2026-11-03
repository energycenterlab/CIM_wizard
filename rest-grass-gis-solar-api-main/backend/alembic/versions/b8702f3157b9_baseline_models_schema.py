"""baseline_models_schema

Revision ID: b8702f3157b9
Revises:
Create Date: 2026-03-10

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "b8702f3157b9"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

def upgrade() -> None:
    # 0. Ensure schema exists
    op.execute("CREATE SCHEMA IF NOT EXISTS models")

    # 1. Users Table
    op.create_table(
        'users',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('actinia_username', sa.String(), nullable=False),
        sa.Column('role', sa.String(), nullable=False),
        sa.Column('group', sa.String(), nullable=False),
        sa.Column('full_name', sa.String(), nullable=True),
        sa.Column('email', sa.String(), nullable=True),
        sa.Column('preferences', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('actinia_username'),
        sa.UniqueConstraint('email'),
        schema='models'
    )
    op.create_index(op.f('ix_models_users_id'), 'users', ['id'], unique=False, schema='models')

    # 2. Sessions Table
    op.create_table(
        'sessions',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('refresh_token', sa.Text(), nullable=False),
        sa.Column('expires_at', sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column('device_info', sa.String(length=255), nullable=True),
        sa.Column('ip_address', sa.String(length=45), nullable=True),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('last_used_at', sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column('revoked_at', sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column('revoke_reason', sa.String(length=255), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['user_id'], ['models.users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        schema='models'
    )
    op.create_index(op.f('ix_models_sessions_id'), 'sessions', ['id'], unique=False, schema='models')

    # 3. Files Table
    op.create_table(
        'files',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('filename', sa.String(length=255), nullable=False),
        sa.Column('file_path', sa.String(length=255), nullable=False),
        sa.Column('file_type', sa.String(length=50), nullable=True),
        sa.Column('validation_status', sa.String(length=50), nullable=True),
        sa.Column('projection_epsg', sa.Integer(), nullable=True),
        sa.Column('validation_error', sa.Text(), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['user_id'], ['models.users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        schema='models'
    )
    op.create_index(op.f('ix_models_files_id'), 'files', ['id'], unique=False, schema='models')
    op.create_index(op.f('ix_models_files_user_id'), 'files', ['user_id'], unique=False, schema='models')

    # 4. Jobs Table
    op.create_table(
        'jobs',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('job_type', sa.String(length=50), nullable=False),
        sa.Column('status', sa.String(length=50), nullable=False),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column('parameters', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.ForeignKeyConstraint(['user_id'], ['models.users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        schema='models'
    )
    op.create_index(op.f('ix_models_jobs_id'), 'jobs', ['id'], unique=False, schema='models')
    op.create_index('ix_models_jobs_user_created_at', 'jobs', ['user_id', 'created_at'], unique=False, schema='models')

    # 5. Results Table
    op.create_table(
        'results',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('job_id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('result_name', sa.String(length=255), nullable=False),
        sa.Column('result_type', sa.String(length=50), nullable=False),
        sa.Column('result_format', sa.String(length=50), nullable=False),
        sa.Column('file_path', sa.Text(), nullable=False),
        sa.Column('created_at', sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['job_id'], ['models.jobs.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['models.users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('job_id', 'file_path', name='uq_models_results_job_file_path'),
        schema='models'
    )
    op.create_index(op.f('ix_models_results_id'), 'results', ['id'], unique=False, schema='models')
    op.create_index(op.f('ix_models_results_job_id'), 'results', ['job_id'], unique=False, schema='models')
    op.create_index('ix_models_results_user_created_at', 'results', ['user_id', 'created_at'], unique=False, schema='models')

def downgrade() -> None:
    op.drop_table('results', schema='models')
    op.drop_table('jobs', schema='models')
    op.drop_table('files', schema='models')
    op.drop_table('sessions', schema='models')
    op.drop_table('users', schema='models')