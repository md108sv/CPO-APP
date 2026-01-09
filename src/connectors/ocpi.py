"""
OCPI (Open Charge Point Interface) connector.

OCPI is an open protocol used by many CPOs for sharing charger data.
This connector provides a generic implementation that can be configured
for any OCPI-compliant endpoint.

Reference: https://github.com/ocpi/ocpi
"""

from datetime import datetime
from typing import Any

import structlog

from src.connectors.base import BaseConnector, ConnectorRegistry
from src.connectors.schemas import (
    ConnectorData,
    ConnectorTypeEnum,
    EVSEData,
    FetchResult,
    PowerLevelEnum,
    RawResponse,
    SiteData,
    StatusData,
    StatusEnum,
    classify_power_level,
)

logger = structlog.get_logger(__name__)


class OCPIConnector(BaseConnector):
    """
    Generic OCPI connector for CPOs supporting the OCPI standard.

    OCPI provides standardised endpoints for:
    - /locations: Site and charger information
    - /evses: EVSE details
    - /sessions: Active charging sessions (if available)

    This connector maps OCPI structures to our normalised schema.
    """

    cpo_name = "OCPI Generic"

    # OCPI status mapping
    OCPI_STATUS_MAP = {
        "AVAILABLE": StatusEnum.AVAILABLE,
        "BLOCKED": StatusEnum.OUT_OF_SERVICE,
        "CHARGING": StatusEnum.CHARGING,
        "INOPERATIVE": StatusEnum.INOPERATIVE,
        "OUTOFORDER": StatusEnum.OUT_OF_SERVICE,
        "PLANNED": StatusEnum.INOPERATIVE,
        "REMOVED": StatusEnum.INOPERATIVE,
        "RESERVED": StatusEnum.RESERVED,
        "UNKNOWN": StatusEnum.UNKNOWN,
    }

    # OCPI connector type mapping
    OCPI_CONNECTOR_MAP = {
        "CHADEMO": ConnectorTypeEnum.CHADEMO,
        "IEC_62196_T2": ConnectorTypeEnum.TYPE2,
        "IEC_62196_T2_COMBO": ConnectorTypeEnum.CCS,
        "DOMESTIC_A": ConnectorTypeEnum.UNKNOWN,
        "DOMESTIC_B": ConnectorTypeEnum.UNKNOWN,
        "DOMESTIC_C": ConnectorTypeEnum.UNKNOWN,
        "DOMESTIC_D": ConnectorTypeEnum.UNKNOWN,
        "DOMESTIC_E": ConnectorTypeEnum.UNKNOWN,
        "DOMESTIC_F": ConnectorTypeEnum.UNKNOWN,
        "DOMESTIC_G": ConnectorTypeEnum.TYPE2,  # UK 3-pin
        "DOMESTIC_H": ConnectorTypeEnum.UNKNOWN,
        "DOMESTIC_I": ConnectorTypeEnum.UNKNOWN,
        "DOMESTIC_J": ConnectorTypeEnum.UNKNOWN,
        "DOMESTIC_K": ConnectorTypeEnum.UNKNOWN,
        "DOMESTIC_L": ConnectorTypeEnum.UNKNOWN,
        "IEC_60309_2_single_16": ConnectorTypeEnum.UNKNOWN,
        "IEC_60309_2_three_16": ConnectorTypeEnum.UNKNOWN,
        "IEC_60309_2_three_32": ConnectorTypeEnum.UNKNOWN,
        "IEC_60309_2_three_64": ConnectorTypeEnum.UNKNOWN,
        "IEC_62196_T1": ConnectorTypeEnum.UNKNOWN,  # Type 1
        "IEC_62196_T1_COMBO": ConnectorTypeEnum.CCS,  # CCS1
        "IEC_62196_T3A": ConnectorTypeEnum.UNKNOWN,
        "IEC_62196_T3C": ConnectorTypeEnum.CHADEMO,
        "TESLA_R": ConnectorTypeEnum.TESLA,
        "TESLA_S": ConnectorTypeEnum.TESLA,
        "GBT_AC": ConnectorTypeEnum.GB_T,
        "GBT_DC": ConnectorTypeEnum.GB_T,
    }

    def __init__(self, config: dict[str, Any] | None = None, **kwargs: Any):
        """
        Initialize OCPI connector.

        Config options:
        - base_url: OCPI endpoint base URL
        - token: Authorization token
        - version: OCPI version (2.1.1 or 2.2)
        - country_code: Filter by country (e.g., "GB")
        """
        super().__init__(config, **kwargs)
        self.ocpi_base_url = config.get("base_url", "") if config else ""
        self.ocpi_token = config.get("token", "") if config else ""
        self.ocpi_version = config.get("version", "2.2") if config else "2.2"
        self.country_code = config.get("country_code", "GB") if config else "GB"

    def _get_headers(self) -> dict[str, str]:
        """Get OCPI authorization headers."""
        headers = {
            "Accept": "application/json",
        }
        if self.ocpi_token:
            headers["Authorization"] = f"Token {self.ocpi_token}"
        return headers

    def _parse_connector(self, connector_data: dict[str, Any]) -> ConnectorData:
        """Parse OCPI connector to normalised format."""
        connector_type = self.OCPI_CONNECTOR_MAP.get(
            connector_data.get("standard", ""),
            ConnectorTypeEnum.UNKNOWN,
        )

        # Calculate power from voltage and amperage if not provided
        max_power = connector_data.get("max_electric_power", 0)
        if not max_power:
            voltage = connector_data.get("max_voltage", 0)
            amperage = connector_data.get("max_amperage", 0)
            max_power = (voltage * amperage) / 1000 if voltage and amperage else 0

        status = None
        if "status" in connector_data:
            status = StatusData(
                connector_id=connector_data.get("id", ""),
                status=self.OCPI_STATUS_MAP.get(
                    connector_data.get("status", "UNKNOWN"),
                    StatusEnum.UNKNOWN,
                ),
                raw_status=connector_data.get("status"),
            )

        return ConnectorData(
            connector_id=connector_data.get("id", "unknown"),
            external_id=connector_data.get("id"),
            connector_type=connector_type,
            max_power_kw=max_power / 1000 if max_power > 1000 else max_power,  # Handle W vs kW
            max_voltage=connector_data.get("max_voltage"),
            max_amperage=connector_data.get("max_amperage"),
            status=status,
        )

    def _parse_evse(self, evse_data: dict[str, Any]) -> EVSEData:
        """Parse OCPI EVSE to normalised format."""
        connectors = [
            self._parse_connector(c)
            for c in evse_data.get("connectors", [])
        ]

        # Calculate max power from connectors
        max_power = max((c.max_power_kw for c in connectors), default=0)

        return EVSEData(
            evse_id=evse_data.get("evse_id", evse_data.get("uid", "")),
            external_id=evse_data.get("evse_id"),
            max_power_kw=max_power,
            power_level=classify_power_level(max_power),
            connectors=connectors,
            metadata={
                "capabilities": evse_data.get("capabilities", []),
                "floor_level": evse_data.get("floor_level"),
                "physical_reference": evse_data.get("physical_reference"),
            },
        )

    def _parse_location(self, location_data: dict[str, Any]) -> SiteData:
        """Parse OCPI location to normalised site format."""
        coords = location_data.get("coordinates", {})

        evses = [
            self._parse_evse(e)
            for e in location_data.get("evses", [])
        ]

        # Determine site type from facility or parking type
        site_type = None
        facilities = location_data.get("facilities", [])
        parking_type = location_data.get("parking_type", "")

        if "FUEL_STATION" in facilities or parking_type == "ON_STREET":
            site_type = "forecourt"
        elif "MALL" in facilities or "SUPERMARKET" in facilities:
            site_type = "retail"
        elif "RESTAURANT" in facilities or "HOTEL" in facilities:
            site_type = "destination"

        return SiteData(
            site_id=location_data.get("id", ""),
            external_id=location_data.get("id"),
            name=location_data.get("name", "Unknown"),
            address=location_data.get("address"),
            postcode=location_data.get("postal_code"),
            city=location_data.get("city"),
            county=location_data.get("state"),
            latitude=float(coords.get("latitude", 0)),
            longitude=float(coords.get("longitude", 0)),
            site_type=site_type,
            operator_name=location_data.get("operator", {}).get("name"),
            is_24_hours=location_data.get("opening_times", {}).get("twentyfourseven"),
            evses=evses,
            metadata={
                "country": location_data.get("country"),
                "time_zone": location_data.get("time_zone"),
                "facilities": facilities,
                "charging_when_closed": location_data.get("charging_when_closed"),
            },
        )

    async def fetch_sites(self) -> FetchResult:
        """Fetch all locations from OCPI endpoint."""
        if not self.ocpi_base_url:
            return FetchResult(
                cpo_slug=self.cpo_slug,
                success=False,
                error="OCPI base URL not configured",
            )

        try:
            url = f"{self.ocpi_base_url}/locations"
            data, raw_response = await self.get(
                url,
                headers=self._get_headers(),
            )

            if not data:
                return FetchResult(
                    cpo_slug=self.cpo_slug,
                    success=False,
                    error="Empty response from OCPI endpoint",
                    raw_response=raw_response,
                )

            # OCPI wraps data in a 'data' field
            locations_data = data.get("data", data) if isinstance(data, dict) else data

            sites = []
            for loc in locations_data:
                # Filter by country if configured
                if self.country_code and loc.get("country") != self.country_code:
                    continue

                try:
                    site = self._parse_location(loc)
                    sites.append(site)
                except Exception as e:
                    logger.warning(
                        "Failed to parse location",
                        location_id=loc.get("id"),
                        error=str(e),
                    )

            # Filter to ultra-rapid only
            sites = self.filter_ultra_rapid(sites)

            self.last_fetch_time = datetime.utcnow()

            return FetchResult(
                cpo_slug=self.cpo_slug,
                success=True,
                sites=sites,
                raw_response=raw_response,
            )

        except Exception as e:
            logger.error("OCPI fetch failed", error=str(e), cpo=self.cpo_slug)
            return FetchResult(
                cpo_slug=self.cpo_slug,
                success=False,
                error=str(e),
            )

    async def fetch_status(self) -> FetchResult:
        """
        Fetch current status for all connectors.

        For OCPI, status is typically included in the locations response,
        so we reuse that data.
        """
        result = await self.fetch_sites()

        if result.success:
            # Extract status updates from site data
            status_updates = []
            for site in result.sites:
                for evse in site.evses:
                    for connector in evse.connectors:
                        if connector.status:
                            status_updates.append(connector.status)

            result.status_updates = status_updates

        return result


# Register a generic OCPI connector
@ConnectorRegistry.register("ocpi-generic")
class GenericOCPIConnector(OCPIConnector):
    """Generic OCPI connector that can be configured for any OCPI endpoint."""

    cpo_name = "Generic OCPI"
