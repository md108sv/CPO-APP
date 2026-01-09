"""Initial schema with TimescaleDB support.

Revision ID: 001_initial
Revises:
Create Date: 2026-01-09
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers
revision: str = "001_initial"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create initial schema with TimescaleDB hypertables."""

    # Enable TimescaleDB extension
    op.execute("CREATE EXTENSION IF NOT EXISTS timescaledb CASCADE")
    op.execute("CREATE EXTENSION IF NOT EXISTS postgis")

    # Create enum types
    op.execute("""
        CREATE TYPE connector_type AS ENUM (
            'CCS', 'CHAdeMO', 'Type2', 'Tesla', 'GB/T', 'Unknown'
        )
    """)

    op.execute("""
        CREATE TYPE power_level AS ENUM (
            'slow', 'fast', 'rapid', 'ultra_rapid'
        )
    """)

    op.execute("""
        CREATE TYPE status_type AS ENUM (
            'available', 'occupied', 'charging', 'reserved',
            'out_of_service', 'offline', 'unknown', 'inoperative'
        )
    """)

    # CPOs table
    op.create_table(
        "cpos",
        sa.Column("id", postgresql.UUID(as_uuid=False), primary_key=True),
        sa.Column("name", sa.String(255), nullable=False, unique=True),
        sa.Column("slug", sa.String(100), nullable=False, unique=True, index=True),
        sa.Column("website", sa.String(500)),
        sa.Column("api_endpoint", sa.String(500)),
        sa.Column("connector_class", sa.String(100)),
        sa.Column("connector_config", postgresql.JSONB),
        sa.Column("is_active", sa.Boolean, nullable=False, default=True),
        sa.Column("last_successful_poll", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    # Sites table
    op.create_table(
        "sites",
        sa.Column("id", postgresql.UUID(as_uuid=False), primary_key=True),
        sa.Column(
            "cpo_id",
            postgresql.UUID(as_uuid=False),
            sa.ForeignKey("cpos.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("name", sa.String(500), nullable=False),
        sa.Column("external_id", sa.String(255)),
        sa.Column("address", sa.Text),
        sa.Column("postcode", sa.String(20), index=True),
        sa.Column("city", sa.String(255)),
        sa.Column("county", sa.String(255)),
        sa.Column("latitude", sa.Float, nullable=False),
        sa.Column("longitude", sa.Float, nullable=False),
        sa.Column("site_type", sa.String(100)),
        sa.Column("operator_name", sa.String(255)),
        sa.Column("is_24_hours", sa.Boolean),
        sa.Column("metadata", postgresql.JSONB),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("cpo_id", "external_id", name="uq_sites_cpo_external_id"),
    )
    op.create_index("ix_sites_location", "sites", ["latitude", "longitude"])

    # EVSEs table
    op.create_table(
        "evses",
        sa.Column("id", postgresql.UUID(as_uuid=False), primary_key=True),
        sa.Column(
            "site_id",
            postgresql.UUID(as_uuid=False),
            sa.ForeignKey("sites.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("evse_id", sa.String(255)),
        sa.Column("external_id", sa.String(255)),
        sa.Column("serial_number", sa.String(255)),
        sa.Column("max_power_kw", sa.Float, nullable=False),
        sa.Column(
            "power_level",
            postgresql.ENUM("slow", "fast", "rapid", "ultra_rapid", name="power_level", create_type=False),
            nullable=False,
        ),
        sa.Column("manufacturer", sa.String(255)),
        sa.Column("model", sa.String(255)),
        sa.Column("metadata", postgresql.JSONB),
        sa.Column("is_active", sa.Boolean, nullable=False, default=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("site_id", "external_id", name="uq_evses_site_external_id"),
    )
    op.create_index("ix_evses_power", "evses", ["max_power_kw"])

    # Connectors table
    op.create_table(
        "connectors",
        sa.Column("id", postgresql.UUID(as_uuid=False), primary_key=True),
        sa.Column(
            "evse_id",
            postgresql.UUID(as_uuid=False),
            sa.ForeignKey("evses.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("connector_id", sa.String(50)),
        sa.Column("external_id", sa.String(255)),
        sa.Column(
            "connector_type",
            postgresql.ENUM("CCS", "CHAdeMO", "Type2", "Tesla", "GB/T", "Unknown", name="connector_type", create_type=False),
            nullable=False,
        ),
        sa.Column("max_power_kw", sa.Float, nullable=False),
        sa.Column("max_voltage", sa.Integer),
        sa.Column("max_amperage", sa.Integer),
        sa.Column(
            "current_status",
            postgresql.ENUM("available", "occupied", "charging", "reserved", "out_of_service", "offline", "unknown", "inoperative", name="status_type", create_type=False),
            nullable=False,
            default="unknown",
        ),
        sa.Column("status_updated_at", sa.DateTime(timezone=True)),
        sa.Column("metadata", postgresql.JSONB),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("evse_id", "connector_id", name="uq_connectors_evse_connector_id"),
    )
    op.create_index("ix_connectors_type", "connectors", ["connector_type"])
    op.create_index("ix_connectors_status", "connectors", ["current_status"])

    # Status events table (will become hypertable)
    op.create_table(
        "status_events",
        sa.Column("timestamp", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "connector_id",
            postgresql.UUID(as_uuid=False),
            sa.ForeignKey("connectors.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "status",
            postgresql.ENUM("available", "occupied", "charging", "reserved", "out_of_service", "offline", "unknown", "inoperative", name="status_type", create_type=False),
            nullable=False,
        ),
        sa.Column(
            "previous_status",
            postgresql.ENUM("available", "occupied", "charging", "reserved", "out_of_service", "offline", "unknown", "inoperative", name="status_type", create_type=False),
        ),
        sa.Column("power_kw", sa.Float),
        sa.Column("soc_percent", sa.Float),
        sa.Column("source", sa.String(50)),
        sa.Column("raw_status", sa.String(100)),
        sa.Column("is_interpolated", sa.Boolean, default=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("timestamp", "connector_id"),
    )

    # Convert to TimescaleDB hypertable with 1-day chunks
    op.execute("""
        SELECT create_hypertable(
            'status_events',
            'timestamp',
            chunk_time_interval => INTERVAL '1 day',
            if_not_exists => TRUE
        )
    """)

    # Create indexes on hypertable
    op.execute("""
        CREATE INDEX ix_status_events_connector_time
        ON status_events (connector_id, timestamp DESC)
    """)
    op.execute("""
        CREATE INDEX ix_status_events_status
        ON status_events (status)
    """)

    # Enable compression on older chunks (after 7 days)
    op.execute("""
        ALTER TABLE status_events SET (
            timescaledb.compress,
            timescaledb.compress_segmentby = 'connector_id',
            timescaledb.compress_orderby = 'timestamp DESC'
        )
    """)
    op.execute("""
        SELECT add_compression_policy('status_events', INTERVAL '7 days')
    """)

    # Connector current status table
    op.create_table(
        "connector_status_current",
        sa.Column(
            "connector_id",
            postgresql.UUID(as_uuid=False),
            sa.ForeignKey("connectors.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "status",
            postgresql.ENUM("available", "occupied", "charging", "reserved", "out_of_service", "offline", "unknown", "inoperative", name="status_type", create_type=False),
            nullable=False,
        ),
        sa.Column("since", sa.DateTime(timezone=True), nullable=False),
        sa.Column("duration_seconds", sa.Integer),
        sa.Column("last_updated", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    # Hourly utilisation table (hypertable)
    op.create_table(
        "hourly_utilisation",
        sa.Column("hour", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "connector_id",
            postgresql.UUID(as_uuid=False),
            sa.ForeignKey("connectors.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("time_available", sa.Integer, nullable=False, default=0),
        sa.Column("time_occupied", sa.Integer, nullable=False, default=0),
        sa.Column("time_out_of_service", sa.Integer, nullable=False, default=0),
        sa.Column("time_offline", sa.Integer, nullable=False, default=0),
        sa.Column("time_reserved", sa.Integer, nullable=False, default=0),
        sa.Column("utilisation_rate", sa.Float, nullable=False, default=0.0),
        sa.Column("availability_rate", sa.Float, nullable=False, default=0.0),
        sa.Column("reliability_rate", sa.Float, nullable=False, default=0.0),
        sa.Column("session_count", sa.Integer, nullable=False, default=0),
        sa.Column("avg_session_minutes", sa.Float),
        sa.Column("energy_kwh", sa.Float),
        sa.Column("sample_count", sa.Integer, nullable=False, default=0),
        sa.Column("data_completeness", sa.Float, nullable=False, default=0.0),
        sa.Column("has_gaps", sa.Boolean, nullable=False, default=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("hour", "connector_id"),
    )

    # Convert to hypertable
    op.execute("""
        SELECT create_hypertable(
            'hourly_utilisation',
            'hour',
            chunk_time_interval => INTERVAL '7 days',
            if_not_exists => TRUE
        )
    """)

    # Daily utilisation table
    op.create_table(
        "daily_utilisation",
        sa.Column("date", sa.Date, nullable=False),
        sa.Column(
            "site_id",
            postgresql.UUID(as_uuid=False),
            sa.ForeignKey("sites.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("total_connectors", sa.Integer, nullable=False, default=0),
        sa.Column("active_connectors", sa.Integer, nullable=False, default=0),
        sa.Column("avg_utilisation_rate", sa.Float, nullable=False, default=0.0),
        sa.Column("min_utilisation_rate", sa.Float, nullable=False, default=0.0),
        sa.Column("max_utilisation_rate", sa.Float, nullable=False, default=0.0),
        sa.Column("avg_availability_rate", sa.Float, nullable=False, default=0.0),
        sa.Column("avg_reliability_rate", sa.Float, nullable=False, default=0.0),
        sa.Column("peak_hour", sa.SmallInteger),
        sa.Column("peak_utilisation_rate", sa.Float),
        sa.Column("total_sessions", sa.Integer, nullable=False, default=0),
        sa.Column("avg_session_minutes", sa.Float),
        sa.Column("total_energy_kwh", sa.Float),
        sa.Column("data_completeness", sa.Float, nullable=False, default=0.0),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("date", "site_id"),
    )
    op.create_index("ix_daily_util_site", "daily_utilisation", ["site_id"])
    op.create_index("ix_daily_util_date", "daily_utilisation", ["date"])

    # Site reliability table
    op.create_table(
        "site_reliability",
        sa.Column(
            "site_id",
            postgresql.UUID(as_uuid=False),
            sa.ForeignKey("sites.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("period", sa.String(20), nullable=False),
        sa.Column("period_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("period_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("uptime_percent", sa.Float, nullable=False, default=0.0),
        sa.Column("full_capacity_percent", sa.Float, nullable=False, default=0.0),
        sa.Column("total_faults", sa.Integer, nullable=False, default=0),
        sa.Column("mean_time_to_repair_hours", sa.Float),
        sa.Column("mean_time_between_failures_hours", sa.Float),
        sa.Column("avg_utilisation_rate", sa.Float, nullable=False, default=0.0),
        sa.Column("peak_utilisation_rate", sa.Float, nullable=False, default=0.0),
        sa.Column("utilisation_vs_network_avg", sa.Float),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("site_id", "period"),
    )

    # CPO metrics table
    op.create_table(
        "cpo_metrics",
        sa.Column(
            "cpo_id",
            postgresql.UUID(as_uuid=False),
            sa.ForeignKey("cpos.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("period", sa.String(20), nullable=False),
        sa.Column("total_sites", sa.Integer, nullable=False, default=0),
        sa.Column("total_evses", sa.Integer, nullable=False, default=0),
        sa.Column("total_connectors", sa.Integer, nullable=False, default=0),
        sa.Column("total_power_kw", sa.Float, nullable=False, default=0.0),
        sa.Column("ultra_rapid_connectors", sa.Integer, nullable=False, default=0),
        sa.Column("ultra_rapid_power_kw", sa.Float, nullable=False, default=0.0),
        sa.Column("avg_utilisation_rate", sa.Float, nullable=False, default=0.0),
        sa.Column("avg_availability_rate", sa.Float, nullable=False, default=0.0),
        sa.Column("avg_reliability_rate", sa.Float, nullable=False, default=0.0),
        sa.Column("unique_postcodes", sa.Integer, nullable=False, default=0),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("cpo_id", "period"),
    )

    # Raw responses table for audit/debugging
    op.create_table(
        "raw_responses",
        sa.Column("id", postgresql.UUID(as_uuid=False), primary_key=True),
        sa.Column("timestamp", sa.DateTime(timezone=True), nullable=False),
        sa.Column("cpo_slug", sa.String(100), nullable=False, index=True),
        sa.Column("endpoint", sa.String(500)),
        sa.Column("response_code", sa.Integer),
        sa.Column("response_body", postgresql.JSONB),
        sa.Column("response_size_bytes", sa.Integer),
        sa.Column("duration_ms", sa.Integer),
        sa.Column("error_message", sa.Text),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    # Convert raw_responses to hypertable
    op.execute("""
        SELECT create_hypertable(
            'raw_responses',
            'timestamp',
            chunk_time_interval => INTERVAL '1 day',
            if_not_exists => TRUE
        )
    """)

    # Set up retention policy - drop raw responses after 30 days
    op.execute("""
        SELECT add_retention_policy('raw_responses', INTERVAL '30 days')
    """)


def downgrade() -> None:
    """Drop all tables and extensions."""

    # Drop tables in reverse order
    op.drop_table("raw_responses")
    op.drop_table("cpo_metrics")
    op.drop_table("site_reliability")
    op.drop_table("daily_utilisation")
    op.drop_table("hourly_utilisation")
    op.drop_table("connector_status_current")
    op.drop_table("status_events")
    op.drop_table("connectors")
    op.drop_table("evses")
    op.drop_table("sites")
    op.drop_table("cpos")

    # Drop enum types
    op.execute("DROP TYPE IF EXISTS status_type")
    op.execute("DROP TYPE IF EXISTS power_level")
    op.execute("DROP TYPE IF EXISTS connector_type")

    # Note: We don't drop extensions as they might be used by other schemas
