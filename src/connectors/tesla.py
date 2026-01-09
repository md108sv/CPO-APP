"""
Tesla Supercharger connector (Open to All).

Tesla has been opening its Supercharger network to non-Tesla vehicles
in the UK. These "Open to All" sites have CCS connectors available.

Data sources:
- Tesla provides a public API for supercharger locations
- Status data is available through the Tesla app API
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


@ConnectorRegistry.register("tesla")
class TeslaConnector(BaseConnector):
    """
    Connector for Tesla Supercharger network (Open to All sites).

    Tesla operates the largest ultra-rapid network globally.
    UK sites are increasingly open to non-Tesla vehicles via CCS.
    V3 Superchargers provide up to 250kW.
    """

    cpo_slug = "tesla"
    cpo_name = "Tesla Supercharger"
    base_url = "https://www.tesla.com/cua-api"

    STATUS_MAP = {
        "available": StatusEnum.AVAILABLE,
        "Available": StatusEnum.AVAILABLE,
        "in_use": StatusEnum.OCCUPIED,
        "InUse": StatusEnum.OCCUPIED,
        "occupied": StatusEnum.OCCUPIED,
        "out_of_service": StatusEnum.OUT_OF_SERVICE,
        "offline": StatusEnum.OFFLINE,
        "unknown": StatusEnum.UNKNOWN,
    }

    async def fetch_sites(self) -> FetchResult:
        """Fetch Tesla Supercharger locations open to all vehicles."""
        try:
            # Tesla supercharger API
            url = f"{self.base_url}/supercharger/v1/locations"

            params = {
                "region": "eu",
                "country": "GB",
                "openToNonTesla": "true",  # Only open-to-all sites
            }

            data, raw_response = await self.get(url, params=params)

            if not data:
                # Alternative: fetch from public map API
                url = "https://www.tesla.com/all-locations"
                params = {"type": "supercharger", "region": "gb"}
                data, raw_response = await self.get(url, params=params)

            if not data:
                return FetchResult(
                    cpo_slug=self.cpo_slug,
                    success=False,
                    error="Unable to fetch Tesla data",
                    raw_response=raw_response,
                )

            sites = self._parse_locations(data)
            # All Tesla Superchargers are ultra-rapid

            self.last_fetch_time = datetime.utcnow()

            return FetchResult(
                cpo_slug=self.cpo_slug,
                success=True,
                sites=sites,
                raw_response=raw_response,
            )

        except Exception as e:
            logger.error("Tesla fetch failed", error=str(e))
            return FetchResult(
                cpo_slug=self.cpo_slug,
                success=False,
                error=str(e),
            )

    def _parse_locations(self, data: dict | list) -> list[SiteData]:
        """Parse Tesla API response."""
        locations = data
        if isinstance(data, dict):
            locations = data.get("superchargers", data.get("locations", data.get("results", [])))

        sites = []
        for loc in locations:
            try:
                # Filter for UK only and open to non-Tesla
                country = loc.get("country", loc.get("address", {}).get("country", ""))
                if country.upper() not in ("GB", "UK", "UNITED KINGDOM"):
                    continue

                # Check if open to all
                if not loc.get("openToNonTeslaVehicles", loc.get("openToAll", True)):
                    continue

                site = self._parse_location(loc)
                if site:
                    sites.append(site)
            except Exception as e:
                logger.warning(
                    "Failed to parse Tesla location",
                    location_id=loc.get("id"),
                    error=str(e),
                )

        return sites

    def _parse_location(self, loc: dict[str, Any]) -> SiteData | None:
        """Parse a single Tesla Supercharger location."""
        # Coordinates
        lat = loc.get("latitude") or loc.get("gps", {}).get("latitude")
        lng = loc.get("longitude") or loc.get("gps", {}).get("longitude")

        if not lat or not lng:
            return None

        # Parse stalls (Tesla's term for charge points)
        evses = []
        stalls = loc.get("stalls", loc.get("chargers", []))

        # If no detailed stall data, create from count
        if not stalls:
            stall_count = loc.get("stallCount", loc.get("numChargers", 8))
            max_power = loc.get("powerKilowatt", loc.get("maxPower", 250))

            for i in range(stall_count):
                evses.append(self._create_stall(loc, i, max_power))
        else:
            for idx, stall in enumerate(stalls):
                evse = self._parse_stall(stall, idx, loc)
                if evse:
                    evses.append(evse)

        # Address
        address_data = loc.get("address", {})

        return SiteData(
            site_id=str(loc.get("id", loc.get("locationId", ""))),
            external_id=loc.get("id"),
            name=loc.get("title", loc.get("name", "Tesla Supercharger")),
            address=address_data.get("street") or loc.get("addressLine1"),
            postcode=address_data.get("postalCode") or loc.get("postalCode"),
            city=address_data.get("city") or loc.get("city"),
            latitude=float(lat),
            longitude=float(lng),
            site_type=self._determine_site_type(loc),
            operator_name="Tesla",
            is_24_hours=loc.get("open24Hours", True),
            evses=evses,
            metadata={
                "brand": "Tesla Supercharger",
                "version": loc.get("superchargerVersion", "V3"),
                "amenities": loc.get("amenities", []),
                "openToNonTesla": loc.get("openToNonTeslaVehicles", True),
            },
        )

    def _determine_site_type(self, loc: dict[str, Any]) -> str:
        """Determine site type from location data."""
        name = loc.get("title", loc.get("name", "")).lower()
        loc_type = loc.get("locationType", "").lower()

        if "services" in name or "motorway" in name:
            return "motorway_services"
        elif any(x in name for x in ["hotel", "restaurant", "shopping"]):
            return "destination"
        elif "retail" in loc_type:
            return "retail"
        else:
            return "supercharger"

    def _create_stall(
        self, loc: dict[str, Any], idx: int, max_power: float
    ) -> EVSEData:
        """Create an EVSE from location-level data."""
        site_id = loc.get("id", "unknown")

        # Tesla V3 has 250kW CCS, V2 has up to 150kW
        version = loc.get("superchargerVersion", "V3")
        if version == "V2":
            max_power = min(max_power, 150)

        connectors = [
            ConnectorData(
                connector_id=f"{site_id}-{idx+1}-CCS",
                connector_type=ConnectorTypeEnum.CCS,
                max_power_kw=max_power,
                status=StatusData(
                    connector_id=f"{site_id}-{idx+1}-CCS",
                    status=StatusEnum.UNKNOWN,
                ),
            ),
        ]

        return EVSEData(
            evse_id=f"{site_id}-{idx+1}",
            external_id=f"{site_id}-{idx+1}",
            max_power_kw=max_power,
            power_level=classify_power_level(max_power),
            manufacturer="Tesla",
            model=f"Supercharger {version}",
            connectors=connectors,
        )

    def _parse_stall(
        self, stall: dict[str, Any], idx: int, loc: dict[str, Any]
    ) -> EVSEData | None:
        """Parse a Tesla stall to EVSE."""
        max_power = stall.get("powerKilowatt", stall.get("power", 250))

        # Tesla open-to-all sites have CCS connectors
        connectors = [
            ConnectorData(
                connector_id=f"{stall.get('id', idx)}-CCS",
                connector_type=ConnectorTypeEnum.CCS,
                max_power_kw=max_power,
                status=self._parse_status(stall),
            ),
        ]

        return EVSEData(
            evse_id=str(stall.get("id", f"stall-{idx}")),
            external_id=stall.get("id"),
            max_power_kw=max_power,
            power_level=classify_power_level(max_power),
            manufacturer="Tesla",
            model=f"Supercharger {loc.get('superchargerVersion', 'V3')}",
            connectors=connectors,
            metadata={
                "stallNumber": stall.get("stallNumber"),
            },
        )

    def _parse_status(self, data: dict[str, Any]) -> StatusData:
        """Parse status from stall data."""
        raw_status = data.get("status", data.get("state", "unknown"))
        status = self.STATUS_MAP.get(raw_status.lower(), StatusEnum.UNKNOWN)

        return StatusData(
            connector_id=str(data.get("id", "")),
            status=status,
            raw_status=raw_status,
        )

    async def fetch_status(self) -> FetchResult:
        """Fetch current status for all Tesla Superchargers."""
        # Tesla's status API requires authentication for real-time data
        # Fall back to location data which includes availability counts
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
