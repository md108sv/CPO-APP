"""
Data transfer schemas for connector responses.

These Pydantic models define the normalised structure that all CPO connectors
must output, regardless of the source API format.
"""

from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field, field_validator


class ConnectorTypeEnum(str, Enum):
    """Standardised connector types."""

    CCS = "CCS"
    CHADEMO = "CHAdeMO"
    TYPE2 = "Type2"
    TESLA = "Tesla"
    GB_T = "GB/T"
    UNKNOWN = "Unknown"


class StatusEnum(str, Enum):
    """Standardised status values."""

    AVAILABLE = "available"
    OCCUPIED = "occupied"
    CHARGING = "charging"
    RESERVED = "reserved"
    OUT_OF_SERVICE = "out_of_service"
    OFFLINE = "offline"
    UNKNOWN = "unknown"
    INOPERATIVE = "inoperative"


class PowerLevelEnum(str, Enum):
    """Power level classification."""

    SLOW = "slow"  # <= 7kW
    FAST = "fast"  # 7-22kW
    RAPID = "rapid"  # 22-100kW
    ULTRA_RAPID = "ultra_rapid"  # >= 100kW


class StatusData(BaseModel):
    """Status information for a single connector."""

    connector_id: str = Field(..., description="Unique connector identifier")
    status: StatusEnum = Field(..., description="Normalised status")
    raw_status: str | None = Field(None, description="Original status from CPO")
    timestamp: datetime = Field(default_factory=datetime.utcnow)
    power_kw: float | None = Field(None, ge=0, description="Current power delivery")
    soc_percent: float | None = Field(None, ge=0, le=100)

    @field_validator("status", mode="before")
    @classmethod
    def normalise_status(cls, v: str) -> StatusEnum:
        """Normalise various status strings to standard enum."""
        if isinstance(v, StatusEnum):
            return v

        status_map = {
            # Available variations
            "available": StatusEnum.AVAILABLE,
            "free": StatusEnum.AVAILABLE,
            "idle": StatusEnum.AVAILABLE,
            "ready": StatusEnum.AVAILABLE,
            # Occupied variations
            "occupied": StatusEnum.OCCUPIED,
            "charging": StatusEnum.CHARGING,
            "in_use": StatusEnum.OCCUPIED,
            "inuse": StatusEnum.OCCUPIED,
            "busy": StatusEnum.OCCUPIED,
            "finishing": StatusEnum.OCCUPIED,
            # Reserved
            "reserved": StatusEnum.RESERVED,
            "blocked": StatusEnum.RESERVED,
            # Out of service
            "out_of_service": StatusEnum.OUT_OF_SERVICE,
            "outofservice": StatusEnum.OUT_OF_SERVICE,
            "faulted": StatusEnum.OUT_OF_SERVICE,
            "fault": StatusEnum.OUT_OF_SERVICE,
            "error": StatusEnum.OUT_OF_SERVICE,
            "unavailable": StatusEnum.OUT_OF_SERVICE,
            "suspended": StatusEnum.OUT_OF_SERVICE,
            # Offline
            "offline": StatusEnum.OFFLINE,
            "disconnected": StatusEnum.OFFLINE,
            "no_communication": StatusEnum.OFFLINE,
            # Inoperative
            "inoperative": StatusEnum.INOPERATIVE,
            "planned": StatusEnum.INOPERATIVE,
            "removed": StatusEnum.INOPERATIVE,
        }

        normalised = status_map.get(v.lower().strip(), StatusEnum.UNKNOWN)
        return normalised


class ConnectorData(BaseModel):
    """Data for a single charging connector."""

    connector_id: str = Field(..., description="Unique identifier within EVSE")
    external_id: str | None = Field(None, description="CPO's connector ID")
    connector_type: ConnectorTypeEnum = Field(default=ConnectorTypeEnum.UNKNOWN)
    max_power_kw: float = Field(..., gt=0, description="Maximum power in kW")
    max_voltage: int | None = Field(None, gt=0)
    max_amperage: int | None = Field(None, gt=0)
    status: StatusData | None = Field(None, description="Current status")

    @field_validator("connector_type", mode="before")
    @classmethod
    def normalise_connector_type(cls, v: str) -> ConnectorTypeEnum:
        """Normalise connector type strings."""
        if isinstance(v, ConnectorTypeEnum):
            return v

        type_map = {
            # CCS variations
            "ccs": ConnectorTypeEnum.CCS,
            "ccs2": ConnectorTypeEnum.CCS,
            "ccs_combo_2": ConnectorTypeEnum.CCS,
            "combo2": ConnectorTypeEnum.CCS,
            "combo": ConnectorTypeEnum.CCS,
            "iec_62196_t2_combo": ConnectorTypeEnum.CCS,
            # CHAdeMO
            "chademo": ConnectorTypeEnum.CHADEMO,
            "iec_62196_t3c": ConnectorTypeEnum.CHADEMO,
            # Type 2
            "type2": ConnectorTypeEnum.TYPE2,
            "type_2": ConnectorTypeEnum.TYPE2,
            "iec_62196_t2": ConnectorTypeEnum.TYPE2,
            "mennekes": ConnectorTypeEnum.TYPE2,
            # Tesla
            "tesla": ConnectorTypeEnum.TESLA,
            "tesla_s": ConnectorTypeEnum.TESLA,
            "nacs": ConnectorTypeEnum.TESLA,
            # GB/T
            "gbt": ConnectorTypeEnum.GB_T,
            "gb_t": ConnectorTypeEnum.GB_T,
            "gbt_dc": ConnectorTypeEnum.GB_T,
        }

        normalised = type_map.get(v.lower().strip().replace("-", "_"), ConnectorTypeEnum.UNKNOWN)
        return normalised


def classify_power_level(power_kw: float) -> PowerLevelEnum:
    """Classify power level based on kW rating."""
    if power_kw <= 7:
        return PowerLevelEnum.SLOW
    elif power_kw <= 22:
        return PowerLevelEnum.FAST
    elif power_kw < 100:
        return PowerLevelEnum.RAPID
    else:
        return PowerLevelEnum.ULTRA_RAPID


class EVSEData(BaseModel):
    """Data for an Electric Vehicle Supply Equipment unit."""

    evse_id: str = Field(..., description="Unique EVSE identifier")
    external_id: str | None = Field(None, description="CPO's EVSE ID")
    serial_number: str | None = None
    max_power_kw: float = Field(..., gt=0)
    power_level: PowerLevelEnum | None = None
    manufacturer: str | None = None
    model: str | None = None
    connectors: list[ConnectorData] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)

    def model_post_init(self, __context: Any) -> None:
        """Set power level after initialization."""
        if self.power_level is None:
            self.power_level = classify_power_level(self.max_power_kw)


class SiteData(BaseModel):
    """Data for a charging site/hub."""

    site_id: str = Field(..., description="Unique site identifier")
    external_id: str | None = Field(None, description="CPO's site ID")
    name: str = Field(..., min_length=1)
    address: str | None = None
    postcode: str | None = None
    city: str | None = None
    county: str | None = None
    latitude: float = Field(..., ge=-90, le=90)
    longitude: float = Field(..., ge=-180, le=180)
    site_type: str | None = Field(
        None,
        description="e.g., motorway_services, retail, destination, forecourt",
    )
    operator_name: str | None = None
    is_24_hours: bool | None = None
    evses: list[EVSEData] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("postcode")
    @classmethod
    def normalise_postcode(cls, v: str | None) -> str | None:
        """Normalise UK postcodes to uppercase with correct spacing."""
        if not v:
            return None
        # Remove all spaces and uppercase
        cleaned = v.replace(" ", "").upper()
        # Add space before last 3 characters (UK postcode format)
        if len(cleaned) >= 5:
            return f"{cleaned[:-3]} {cleaned[-3:]}"
        return cleaned


class RawResponse(BaseModel):
    """Raw API response storage."""

    cpo_slug: str
    endpoint: str
    timestamp: datetime = Field(default_factory=datetime.utcnow)
    response_code: int | None = None
    response_body: dict[str, Any] | list[Any] | None = None
    response_size_bytes: int | None = None
    duration_ms: int | None = None
    error_message: str | None = None


class FetchResult(BaseModel):
    """Result from a connector fetch operation."""

    cpo_slug: str
    success: bool
    sites: list[SiteData] = Field(default_factory=list)
    status_updates: list[StatusData] = Field(default_factory=list)
    raw_response: RawResponse | None = None
    error: str | None = None
    fetch_timestamp: datetime = Field(default_factory=datetime.utcnow)

    @property
    def total_connectors(self) -> int:
        """Count total connectors across all sites."""
        return sum(
            len(evse.connectors)
            for site in self.sites
            for evse in site.evses
        )

    @property
    def ultra_rapid_count(self) -> int:
        """Count ultra-rapid connectors (>=100kW)."""
        return sum(
            1
            for site in self.sites
            for evse in site.evses
            for conn in evse.connectors
            if conn.max_power_kw >= 100
        )
