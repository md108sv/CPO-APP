"""
Analytics models for pre-aggregated utilisation data.

These tables store computed metrics for fast dashboard queries.
They are populated by scheduled aggregation jobs.
"""

from datetime import datetime

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.models.base import Base


class HourlyUtilisation(Base):
    """
    Hourly utilisation metrics per connector.

    Pre-aggregated from status_events for efficient time-series analysis.
    """

    __tablename__ = "hourly_utilisation"

    # Primary key components
    hour: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        primary_key=True,
        comment="Start of the hour (truncated timestamp)",
    )
    connector_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("connectors.id", ondelete="CASCADE"),
        primary_key=True,
    )

    # Time breakdown (in seconds, max 3600 per hour)
    time_available: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        comment="Seconds in AVAILABLE status",
    )
    time_occupied: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        comment="Seconds in OCCUPIED/CHARGING status",
    )
    time_out_of_service: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        comment="Seconds in OUT_OF_SERVICE status",
    )
    time_offline: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        comment="Seconds in OFFLINE/UNKNOWN status",
    )
    time_reserved: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        comment="Seconds in RESERVED status",
    )

    # Derived metrics
    utilisation_rate: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        default=0.0,
        comment="occupied / (available + occupied) - core utilisation metric",
    )
    availability_rate: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        default=0.0,
        comment="(available + occupied) / total - uptime metric",
    )
    reliability_rate: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        default=0.0,
        comment="1 - (out_of_service + offline) / total - reliability metric",
    )

    # Session metrics (if derivable from status transitions)
    session_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        comment="Number of charging sessions started",
    )
    avg_session_minutes: Mapped[float | None] = mapped_column(
        Float,
        comment="Average session duration in minutes",
    )

    # Energy metrics (if available from source)
    energy_kwh: Mapped[float | None] = mapped_column(
        Float,
        comment="Total energy delivered in kWh",
    )

    # Data quality
    sample_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        comment="Number of status samples in this hour",
    )
    data_completeness: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        default=0.0,
        comment="Percentage of expected samples received",
    )
    has_gaps: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        comment="True if there were data gaps requiring interpolation",
    )

    __table_args__ = (
        Index("ix_hourly_util_connector", "connector_id"),
        Index("ix_hourly_util_hour", "hour"),
    )


class DailyUtilisation(Base):
    """
    Daily utilisation metrics aggregated at site level.

    Provides a higher-level view for trend analysis.
    """

    __tablename__ = "daily_utilisation"

    # Primary key components
    date: Mapped[datetime] = mapped_column(
        Date,
        primary_key=True,
    )
    site_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("sites.id", ondelete="CASCADE"),
        primary_key=True,
    )

    # Charger counts
    total_connectors: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    active_connectors: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        comment="Connectors with any data",
    )

    # Aggregate utilisation (weighted averages across connectors)
    avg_utilisation_rate: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    min_utilisation_rate: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    max_utilisation_rate: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)

    avg_availability_rate: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    avg_reliability_rate: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)

    # Peak metrics
    peak_hour: Mapped[int | None] = mapped_column(
        SmallInteger,
        comment="Hour of day (0-23) with highest utilisation",
    )
    peak_utilisation_rate: Mapped[float | None] = mapped_column(Float)

    # Session totals
    total_sessions: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    avg_session_minutes: Mapped[float | None] = mapped_column(Float)

    # Energy totals
    total_energy_kwh: Mapped[float | None] = mapped_column(Float)

    # Data quality
    data_completeness: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)

    __table_args__ = (
        Index("ix_daily_util_site", "site_id"),
        Index("ix_daily_util_date", "date"),
    )


class SiteReliability(Base):
    """
    Rolling reliability metrics per site.

    Tracks uptime and service quality over time windows.
    """

    __tablename__ = "site_reliability"

    # Primary key
    site_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("sites.id", ondelete="CASCADE"),
        primary_key=True,
    )
    period: Mapped[str] = mapped_column(
        String(20),
        primary_key=True,
        comment="Period type: 7d, 30d, 90d",
    )

    # Time window
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    # Reliability metrics
    uptime_percent: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        default=0.0,
        comment="Percentage of time at least one connector was operational",
    )
    full_capacity_percent: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        default=0.0,
        comment="Percentage of time ALL connectors were operational",
    )

    # Fault metrics
    total_faults: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        comment="Number of out_of_service events",
    )
    mean_time_to_repair_hours: Mapped[float | None] = mapped_column(
        Float,
        comment="Average duration of out_of_service periods",
    )
    mean_time_between_failures_hours: Mapped[float | None] = mapped_column(
        Float,
        comment="Average time between fault occurrences",
    )

    # Utilisation summary
    avg_utilisation_rate: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    peak_utilisation_rate: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)

    # Comparison metrics
    utilisation_vs_network_avg: Mapped[float | None] = mapped_column(
        Float,
        comment="Percentage difference from network average",
    )

    __table_args__ = (
        Index("ix_site_reliability_site", "site_id"),
    )


class CPOMetrics(Base):
    """
    Network-wide metrics per CPO.

    High-level KPIs for comparing operators.
    """

    __tablename__ = "cpo_metrics"

    cpo_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("cpos.id", ondelete="CASCADE"),
        primary_key=True,
    )
    period: Mapped[str] = mapped_column(
        String(20),
        primary_key=True,
        comment="Period type: 7d, 30d, 90d",
    )

    # Network size
    total_sites: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_evses: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_connectors: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_power_kw: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)

    # Ultra-rapid specific (≥100kW)
    ultra_rapid_connectors: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    ultra_rapid_power_kw: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)

    # Aggregate performance
    avg_utilisation_rate: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    avg_availability_rate: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    avg_reliability_rate: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)

    # Geographic spread
    unique_postcodes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    __table_args__ = (
        Index("ix_cpo_metrics_cpo", "cpo_id"),
    )
