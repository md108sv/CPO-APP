"""
Charger domain models.

This module defines the core entities for EV charging infrastructure:
- CPO (Charge Point Operator)
- Site (Physical location / hub)
- EVSE (Electric Vehicle Supply Equipment - the charging unit)
- Connector (Individual charging port on an EVSE)
- StatusEvent (Time-series status records)
"""

import enum
from datetime import datetime
from typing import TYPE_CHECKING
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.models.base import Base


class ConnectorType(str, enum.Enum):
    """Standard EV connector types."""

    CCS = "CCS"  # Combined Charging System (DC)
    CHADEMO = "CHAdeMO"  # Japanese DC standard
    TYPE2 = "Type2"  # AC connector (Mennekes)
    TESLA = "Tesla"  # Tesla proprietary
    GB_T = "GB/T"  # Chinese DC standard
    UNKNOWN = "Unknown"


class PowerLevel(str, enum.Enum):
    """Power level classifications for UK market."""

    SLOW = "slow"  # <= 7kW
    FAST = "fast"  # 7-22kW
    RAPID = "rapid"  # 22-100kW
    ULTRA_RAPID = "ultra_rapid"  # >= 100kW


class StatusType(str, enum.Enum):
    """
    Connector status types.

    Based on OCPI status definitions with additions for edge cases.
    """

    AVAILABLE = "available"  # Ready for use
    OCCUPIED = "occupied"  # Currently in use (charging)
    CHARGING = "charging"  # Explicitly charging (some APIs distinguish)
    RESERVED = "reserved"  # Reserved but not in use
    OUT_OF_SERVICE = "out_of_service"  # Temporarily unavailable
    OFFLINE = "offline"  # No communication with charger
    UNKNOWN = "unknown"  # Status cannot be determined
    INOPERATIVE = "inoperative"  # Long-term unavailable


class CPO(Base):
    """
    Charge Point Operator (CPO).

    Represents a company that operates charging infrastructure.
    """

    __tablename__ = "cpos"

    id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        default=lambda: str(uuid4()),
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    slug: Mapped[str] = mapped_column(String(100), nullable=False, unique=True, index=True)

    # Contact and identification
    website: Mapped[str | None] = mapped_column(String(500))
    api_endpoint: Mapped[str | None] = mapped_column(String(500))

    # Connector configuration
    connector_class: Mapped[str | None] = mapped_column(
        String(100),
        comment="Python class name for the CPO-specific connector",
    )
    connector_config: Mapped[dict | None] = mapped_column(
        JSONB,
        comment="CPO-specific configuration for the connector",
    )

    # Status
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_successful_poll: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Relationships
    sites: Mapped[list["Site"]] = relationship(
        "Site",
        back_populates="cpo",
        cascade="all, delete-orphan",
    )

    def __repr__(self) -> str:
        return f"<CPO(name={self.name}, slug={self.slug})>"


class Site(Base):
    """
    Charging site / hub.

    A physical location containing one or more EVSEs.
    """

    __tablename__ = "sites"

    id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        default=lambda: str(uuid4()),
    )
    cpo_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("cpos.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    # Identification
    name: Mapped[str] = mapped_column(String(500), nullable=False)
    external_id: Mapped[str | None] = mapped_column(
        String(255),
        comment="ID used by the CPO's system",
    )

    # Location
    address: Mapped[str | None] = mapped_column(Text)
    postcode: Mapped[str | None] = mapped_column(String(20), index=True)
    city: Mapped[str | None] = mapped_column(String(255))
    county: Mapped[str | None] = mapped_column(String(255))

    # Geospatial (WGS84)
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)

    # Site characteristics
    site_type: Mapped[str | None] = mapped_column(
        String(100),
        comment="e.g., motorway_services, retail, destination, forecourt",
    )
    operator_name: Mapped[str | None] = mapped_column(
        String(255),
        comment="Site operator if different from CPO",
    )
    is_24_hours: Mapped[bool | None] = mapped_column(Boolean)

    # Metadata
    metadata: Mapped[dict | None] = mapped_column(JSONB)

    # Relationships
    cpo: Mapped["CPO"] = relationship("CPO", back_populates="sites")
    evses: Mapped[list["EVSE"]] = relationship(
        "EVSE",
        back_populates="site",
        cascade="all, delete-orphan",
    )

    # Indexes
    __table_args__ = (
        Index("ix_sites_location", "latitude", "longitude"),
        UniqueConstraint("cpo_id", "external_id", name="uq_sites_cpo_external_id"),
    )

    def __repr__(self) -> str:
        return f"<Site(name={self.name}, cpo_id={self.cpo_id})>"


class EVSE(Base):
    """
    Electric Vehicle Supply Equipment.

    A charging unit at a site, which may have one or more connectors.
    """

    __tablename__ = "evses"

    id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        default=lambda: str(uuid4()),
    )
    site_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("sites.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    # Identification
    evse_id: Mapped[str | None] = mapped_column(
        String(255),
        comment="EVSE ID (e.g., OCPI evse_id)",
    )
    external_id: Mapped[str | None] = mapped_column(
        String(255),
        comment="ID used by the CPO's system",
    )
    serial_number: Mapped[str | None] = mapped_column(String(255))

    # Power specifications
    max_power_kw: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        comment="Maximum power output in kW",
    )
    power_level: Mapped[PowerLevel] = mapped_column(
        Enum(PowerLevel),
        nullable=False,
        index=True,
    )

    # Metadata
    manufacturer: Mapped[str | None] = mapped_column(String(255))
    model: Mapped[str | None] = mapped_column(String(255))
    metadata: Mapped[dict | None] = mapped_column(JSONB)

    # Status
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    # Relationships
    site: Mapped["Site"] = relationship("Site", back_populates="evses")
    connectors: Mapped[list["Connector"]] = relationship(
        "Connector",
        back_populates="evse",
        cascade="all, delete-orphan",
    )

    # Indexes
    __table_args__ = (
        Index("ix_evses_power", "max_power_kw"),
        UniqueConstraint("site_id", "external_id", name="uq_evses_site_external_id"),
    )

    def __repr__(self) -> str:
        return f"<EVSE(id={self.id}, max_power_kw={self.max_power_kw})>"


class Connector(Base):
    """
    Individual charging connector on an EVSE.

    An EVSE may have multiple connectors (e.g., CCS + CHAdeMO).
    """

    __tablename__ = "connectors"

    id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        default=lambda: str(uuid4()),
    )
    evse_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("evses.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    # Identification
    connector_id: Mapped[str | None] = mapped_column(
        String(50),
        comment="Connector number/ID within EVSE",
    )
    external_id: Mapped[str | None] = mapped_column(String(255))

    # Specifications
    connector_type: Mapped[ConnectorType] = mapped_column(
        Enum(ConnectorType),
        nullable=False,
        index=True,
    )
    max_power_kw: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        comment="Maximum power for this connector in kW",
    )
    max_voltage: Mapped[int | None] = mapped_column(Integer)
    max_amperage: Mapped[int | None] = mapped_column(Integer)

    # Current state (denormalized for quick access)
    current_status: Mapped[StatusType] = mapped_column(
        Enum(StatusType),
        default=StatusType.UNKNOWN,
        nullable=False,
        index=True,
    )
    status_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Metadata
    metadata: Mapped[dict | None] = mapped_column(JSONB)

    # Relationships
    evse: Mapped["EVSE"] = relationship("EVSE", back_populates="connectors")
    status_events: Mapped[list["StatusEvent"]] = relationship(
        "StatusEvent",
        back_populates="connector",
        cascade="all, delete-orphan",
    )

    # Indexes
    __table_args__ = (
        UniqueConstraint("evse_id", "connector_id", name="uq_connectors_evse_connector_id"),
    )

    def __repr__(self) -> str:
        return f"<Connector(id={self.id}, type={self.connector_type}, power={self.max_power_kw}kW)>"


class StatusEvent(Base):
    """
    Time-series status record for a connector.

    This is the core data for utilisation analysis.
    Designed for TimescaleDB hypertable with time-based partitioning.
    """

    __tablename__ = "status_events"

    # Composite primary key for TimescaleDB efficiency
    timestamp: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        primary_key=True,
        nullable=False,
    )
    connector_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("connectors.id", ondelete="CASCADE"),
        primary_key=True,
        nullable=False,
    )

    # Status
    status: Mapped[StatusType] = mapped_column(
        Enum(StatusType),
        nullable=False,
        index=True,
    )
    previous_status: Mapped[StatusType | None] = mapped_column(Enum(StatusType))

    # Additional context
    power_kw: Mapped[float | None] = mapped_column(
        Float,
        comment="Actual power being delivered (if available)",
    )
    soc_percent: Mapped[float | None] = mapped_column(
        Float,
        comment="State of charge (if available)",
    )

    # Data quality
    source: Mapped[str | None] = mapped_column(
        String(50),
        comment="Data source identifier",
    )
    raw_status: Mapped[str | None] = mapped_column(
        String(100),
        comment="Original status string from CPO",
    )
    is_interpolated: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        comment="True if status was interpolated due to missing data",
    )

    # Relationships
    connector: Mapped["Connector"] = relationship("Connector", back_populates="status_events")

    # Note: TimescaleDB hypertable and compression configured in migration
    __table_args__ = (
        Index("ix_status_events_connector_time", "connector_id", "timestamp"),
        Index("ix_status_events_status", "status"),
    )

    # Override base class timestamps - we use 'timestamp' as the primary time field
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default="now()",
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default="now()",
        nullable=False,
    )

    def __repr__(self) -> str:
        return f"<StatusEvent(connector={self.connector_id}, status={self.status}, time={self.timestamp})>"


class ConnectorStatus(Base):
    """
    Current status snapshot for dashboard queries.

    Materialized from status_events for fast current-state queries.
    """

    __tablename__ = "connector_status_current"

    connector_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("connectors.id", ondelete="CASCADE"),
        primary_key=True,
    )
    status: Mapped[StatusType] = mapped_column(Enum(StatusType), nullable=False)
    since: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        comment="When the current status began",
    )
    duration_seconds: Mapped[int | None] = mapped_column(
        Integer,
        comment="Duration in current status",
    )
    last_updated: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    def __repr__(self) -> str:
        return f"<ConnectorStatus(connector={self.connector_id}, status={self.status})>"
