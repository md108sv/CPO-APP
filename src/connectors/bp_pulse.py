"""
BP Pulse connector.

BP Pulse (formerly Chargemaster/Polar) is one of the largest UK charging
networks with a mix of slow, fast, rapid and ultra-rapid chargers.

Data sources:
- BP Pulse app/website uses a public API
- Also available via OCPI for roaming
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


@ConnectorRegistry.register("bp-pulse")
class BPPulseConnector(BaseConnector):
    """
    Connector for BP Pulse charging network.

    BP Pulse operates 9,000+ charge points across the UK,
    including ultra-rapid hubs with 150-300kW chargers.
    """

    cpo_slug = "bp-pulse"
    cpo_name = "BP Pulse"
    base_url = "https://api.bp.com/charge"

    STATUS_MAP = {
        "Available": StatusEnum.AVAILABLE,
        "In Use": StatusEnum.OCCUPIED,
        "InUse": StatusEnum.OCCUPIED,
        "Charging": StatusEnum.CHARGING,
        "Reserved": StatusEnum.RESERVED,
        "Faulted": StatusEnum.OUT_OF_SERVICE,
        "Out of Order": StatusEnum.OUT_OF_SERVICE,
        "OutOfService": StatusEnum.OUT_OF_SERVICE,
        "Offline": StatusEnum.OFFLINE,
        "Coming Soon": StatusEnum.INOPERATIVE,
        "Unknown": StatusEnum.UNKNOWN,
    }

    async def fetch_sites(self) -> FetchResult:
        """Fetch BP Pulse locations from their API."""
        try:
            # BP Pulse map API (discovered from bppulse.co.uk/find-a-charger)
            url = f"{self.base_url}/v1/locations"

            # Request UK locations with ultra-rapid filter
            params = {
                "country": "GB",
                "minPower": 100,  # Ultra-rapid only
                "includeStatus": "true",
            }

            data, raw_response = await self.get(url, params=params)

            if not data:
                # Fallback to web endpoint
                url = "https://www.bppulse.co.uk/api/chargers"
                data, raw_response = await self.get(url)

            if not data:
                return FetchResult(
                    cpo_slug=self.cpo_slug,
                    success=False,
                    error="Unable to fetch BP Pulse data",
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
            logger.error("BP Pulse fetch failed", error=str(e))
            return FetchResult(
                cpo_slug=self.cpo_slug,
                success=False,
                error=str(e),
            )

    def _parse_locations(self, data: dict | list) -> list[SiteData]:
        """Parse BP Pulse API response."""
        locations = data.get("locations", data.get("chargers", data))
        if isinstance(locations, dict):
            locations = list(locations.values())

        sites = []
        for loc in locations:
            try:
                site = self._parse_location(loc)
                if site:
                    sites.append(site)
            except Exception as e:
                logger.warning(
                    "Failed to parse BP Pulse location",
                    location_id=loc.get("id"),
                    error=str(e),
                )

        return sites

    def _parse_location(self, loc: dict[str, Any]) -> SiteData | None:
        """Parse a single BP Pulse location."""
        lat = loc.get("latitude") or loc.get("coordinates", {}).get("lat")
        lng = loc.get("longitude") or loc.get("coordinates", {}).get("lng")

        if not lat or not lng:
            return None

        evses = []
        chargers = loc.get("chargers", loc.get("connectors", loc.get("evses", [])))

        for idx, charger in enumerate(chargers):
            evse = self._parse_charger(charger, idx)
            if evse:
                evses.append(evse)

        # Determine site type from location info
        site_type = self._determine_site_type(loc)

        return SiteData(
            site_id=str(loc.get("id", loc.get("locationId", ""))),
            external_id=loc.get("id") or loc.get("locationId"),
            name=loc.get("name", "BP Pulse Location"),
            address=loc.get("address", {}).get("street") or loc.get("street"),
            postcode=loc.get("address", {}).get("postcode") or loc.get("postcode"),
            city=loc.get("address", {}).get("city") or loc.get("city"),
            latitude=float(lat),
            longitude=float(lng),
            site_type=site_type,
            operator_name="BP Pulse",
            is_24_hours=loc.get("open24Hours", loc.get("alwaysOpen")),
            evses=evses,
            metadata={
                "brand": "BP Pulse",
                "locationCode": loc.get("locationCode"),
                "parkingType": loc.get("parkingType"),
                "priceInfo": loc.get("pricing"),
            },
        )

    def _determine_site_type(self, loc: dict[str, Any]) -> str:
        """Determine site type from location data."""
        loc_type = loc.get("locationType", "").lower()
        name = loc.get("name", "").lower()

        if "bp" in name or "forecourt" in loc_type:
            return "forecourt"
        elif "motorway" in name or "services" in name:
            return "motorway_services"
        elif any(x in name for x in ["tesco", "asda", "sainsbury", "retail"]):
            return "retail"
        elif "hub" in loc_type:
            return "charging_hub"
        else:
            return "destination"

    def _parse_charger(self, charger: dict[str, Any], idx: int) -> EVSEData | None:
        """Parse BP Pulse charger to EVSE."""
        max_power = charger.get("maxPower", charger.get("power", charger.get("kw", 0)))

        # Handle W vs kW
        if max_power > 1000:
            max_power = max_power / 1000

        connectors = []
        connector_list = charger.get("connectors", charger.get("sockets", []))

        if not connector_list and max_power > 0:
            # Single connector charger
            conn_type = charger.get("connectorType", charger.get("type", "CCS"))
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
            for cidx, conn in enumerate(connector_list):
                conn_power = conn.get("power", conn.get("kw", max_power))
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

        if not connectors:
            return None

        return EVSEData(
            evse_id=str(charger.get("id", f"evse-{idx}")),
            external_id=charger.get("id"),
            serial_number=charger.get("serialNumber"),
            max_power_kw=max_power,
            power_level=classify_power_level(max_power),
            manufacturer=charger.get("manufacturer"),
            model=charger.get("model"),
            connectors=connectors,
        )

    def _map_connector_type(self, conn_type: str) -> ConnectorTypeEnum:
        """Map BP Pulse connector type to standard enum."""
        if not conn_type:
            return ConnectorTypeEnum.UNKNOWN

        conn_type = conn_type.upper().replace("-", "").replace("_", "").replace(" ", "")
        mapping = {
            "CCS": ConnectorTypeEnum.CCS,
            "CCS2": ConnectorTypeEnum.CCS,
            "CCSCOMBO": ConnectorTypeEnum.CCS,
            "CHADEMO": ConnectorTypeEnum.CHADEMO,
            "TYPE2": ConnectorTypeEnum.TYPE2,
            "MENNEKES": ConnectorTypeEnum.TYPE2,
        }
        return mapping.get(conn_type, ConnectorTypeEnum.UNKNOWN)

    def _parse_status(self, data: dict[str, Any]) -> StatusData:
        """Parse status from charger or connector data."""
        raw_status = data.get("status", data.get("availability", "Unknown"))
        if isinstance(raw_status, dict):
            raw_status = raw_status.get("status", "Unknown")

        status = self.STATUS_MAP.get(raw_status, StatusEnum.UNKNOWN)

        return StatusData(
            connector_id=str(data.get("id", "")),
            status=status,
            raw_status=raw_status,
            power_kw=data.get("currentPower"),
        )

    async def fetch_status(self) -> FetchResult:
        """Fetch current status for all BP Pulse chargers."""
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
