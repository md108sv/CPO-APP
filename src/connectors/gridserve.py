"""
Gridserve Electric Highway connector.

Gridserve operates the Electric Highway network (formerly Ecotricity)
and their own Electric Forecourt locations.

Data sources:
- Gridserve uses a public API for their map at gridserve.com/electric-highway
- The API returns JSON with location and status data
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
    SiteData,
    StatusData,
    StatusEnum,
    classify_power_level,
)

logger = structlog.get_logger(__name__)


@ConnectorRegistry.register("gridserve")
class GridserveConnector(BaseConnector):
    """
    Connector for Gridserve Electric Highway network.

    Gridserve has ~100 sites across UK motorway services with
    ultra-rapid chargers up to 350kW.
    """

    cpo_slug = "gridserve"
    cpo_name = "Gridserve Electric Highway"
    base_url = "https://api.gridserve.com"

    # Gridserve-specific status mapping
    STATUS_MAP = {
        "Available": StatusEnum.AVAILABLE,
        "Charging": StatusEnum.CHARGING,
        "Occupied": StatusEnum.OCCUPIED,
        "Faulted": StatusEnum.OUT_OF_SERVICE,
        "Unavailable": StatusEnum.OUT_OF_SERVICE,
        "Offline": StatusEnum.OFFLINE,
        "OutOfService": StatusEnum.OUT_OF_SERVICE,
        "Unknown": StatusEnum.UNKNOWN,
    }

    async def fetch_sites(self) -> FetchResult:
        """
        Fetch Gridserve locations from their public API.

        Note: The actual endpoint may need to be discovered via
        network inspection of gridserve.com/electric-highway map.
        """
        try:
            # Primary endpoint (discovered from map)
            url = f"{self.base_url}/v1/locations"

            # Try fetching from the API
            data, raw_response = await self.get(url)

            if not data:
                # Fallback to embedded map data endpoint
                url = "https://www.gridserve.com/api/chargers"
                data, raw_response = await self.get(url, use_cache=False)

            if not data:
                return FetchResult(
                    cpo_slug=self.cpo_slug,
                    success=False,
                    error="Unable to fetch Gridserve data",
                    raw_response=raw_response,
                )

            sites = self._parse_locations(data)
            sites = self.filter_ultra_rapid(sites)

            self.last_fetch_time = datetime.utcnow()

            return FetchResult(
                cpo_slug=self.cpo_slug,
                success=True,
                sites=sites,
                raw_response=raw_response,
            )

        except Exception as e:
            logger.error("Gridserve fetch failed", error=str(e))
            return FetchResult(
                cpo_slug=self.cpo_slug,
                success=False,
                error=str(e),
            )

    def _parse_locations(self, data: dict | list) -> list[SiteData]:
        """Parse Gridserve API response to SiteData objects."""
        locations = data.get("locations", data) if isinstance(data, dict) else data
        sites = []

        for loc in locations:
            try:
                site = self._parse_location(loc)
                if site:
                    sites.append(site)
            except Exception as e:
                logger.warning(
                    "Failed to parse Gridserve location",
                    location=loc.get("name", "unknown"),
                    error=str(e),
                )

        return sites

    def _parse_location(self, loc: dict[str, Any]) -> SiteData | None:
        """Parse a single Gridserve location."""
        # Extract coordinates
        lat = loc.get("latitude") or loc.get("lat") or loc.get("coordinates", {}).get("lat")
        lng = loc.get("longitude") or loc.get("lng") or loc.get("coordinates", {}).get("lng")

        if not lat or not lng:
            return None

        # Parse chargers/EVSEs
        evses = []
        chargers = loc.get("chargers", loc.get("evses", []))

        for idx, charger in enumerate(chargers):
            evse = self._parse_charger(charger, idx)
            if evse:
                evses.append(evse)

        # Determine site type
        site_type = "motorway_services"  # Default for Gridserve
        location_type = loc.get("type", "").lower()
        if "forecourt" in location_type:
            site_type = "forecourt"
        elif "retail" in location_type:
            site_type = "retail"

        return SiteData(
            site_id=str(loc.get("id", loc.get("siteId", ""))),
            external_id=loc.get("id") or loc.get("siteId"),
            name=loc.get("name", "Unknown Gridserve Site"),
            address=loc.get("address", {}).get("street") or loc.get("address"),
            postcode=loc.get("address", {}).get("postcode") or loc.get("postcode"),
            city=loc.get("address", {}).get("city") or loc.get("city"),
            latitude=float(lat),
            longitude=float(lng),
            site_type=site_type,
            operator_name="Gridserve",
            is_24_hours=loc.get("open24Hours", True),
            evses=evses,
            metadata={
                "brand": "Electric Highway",
                "amenities": loc.get("amenities", []),
                "host": loc.get("host"),
            },
        )

    def _parse_charger(self, charger: dict[str, Any], idx: int) -> EVSEData | None:
        """Parse a single Gridserve charger to EVSE."""
        max_power = charger.get("maxPower", charger.get("power", 0))

        # Handle kW vs W
        if max_power > 1000:
            max_power = max_power / 1000

        connectors = []
        connector_data = charger.get("connectors", [])

        if not connector_data:
            # Create connector from charger data
            conn_type = charger.get("connectorType", "CCS")
            connectors.append(
                ConnectorData(
                    connector_id=f"{charger.get('id', idx)}-1",
                    external_id=charger.get("id"),
                    connector_type=self._map_connector_type(conn_type),
                    max_power_kw=max_power,
                    status=self._parse_status(charger),
                )
            )
        else:
            for cidx, conn in enumerate(connector_data):
                conn_power = conn.get("maxPower", max_power)
                if conn_power > 1000:
                    conn_power = conn_power / 1000

                connectors.append(
                    ConnectorData(
                        connector_id=f"{charger.get('id', idx)}-{cidx + 1}",
                        external_id=conn.get("id"),
                        connector_type=self._map_connector_type(
                            conn.get("type", conn.get("standard", "CCS"))
                        ),
                        max_power_kw=conn_power,
                        status=self._parse_status(conn),
                    )
                )

        return EVSEData(
            evse_id=str(charger.get("id", f"evse-{idx}")),
            external_id=charger.get("id"),
            serial_number=charger.get("serialNumber"),
            max_power_kw=max_power,
            power_level=classify_power_level(max_power),
            manufacturer=charger.get("manufacturer", "ABB"),  # Common for Gridserve
            model=charger.get("model"),
            connectors=connectors,
            metadata={
                "bay": charger.get("bay"),
                "displayId": charger.get("displayId"),
            },
        )

    def _map_connector_type(self, conn_type: str) -> ConnectorTypeEnum:
        """Map Gridserve connector type to standard enum."""
        conn_type = conn_type.upper().replace("-", "").replace("_", "")
        mapping = {
            "CCS": ConnectorTypeEnum.CCS,
            "CCS2": ConnectorTypeEnum.CCS,
            "CHADEMO": ConnectorTypeEnum.CHADEMO,
            "TYPE2": ConnectorTypeEnum.TYPE2,
        }
        return mapping.get(conn_type, ConnectorTypeEnum.UNKNOWN)

    def _parse_status(self, data: dict[str, Any]) -> StatusData:
        """Parse status from charger or connector data."""
        raw_status = data.get("status", data.get("state", "Unknown"))
        status = self.STATUS_MAP.get(raw_status, StatusEnum.UNKNOWN)

        return StatusData(
            connector_id=str(data.get("id", "")),
            status=status,
            raw_status=raw_status,
            power_kw=data.get("currentPower"),
        )

    async def fetch_status(self) -> FetchResult:
        """
        Fetch current status for all Gridserve chargers.

        Gridserve typically returns status with location data,
        so we reuse fetch_sites.
        """
        result = await self.fetch_sites()

        if result.success:
            status_updates = []
            for site in result.sites:
                for evse in site.evses:
                    for connector in evse.connectors:
                        if connector.status:
                            connector.status.connector_id = connector.connector_id
                            status_updates.append(connector.status)

            result.status_updates = status_updates

        return result
