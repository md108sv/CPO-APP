"""
Instavolt connector.

Instavolt operates a network of rapid and ultra-rapid DC chargers
across the UK, primarily at retail locations and car parks.

Data sources:
- Instavolt provides a public API for their map
- No app required - contactless payment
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


@ConnectorRegistry.register("instavolt")
class InstavoltConnector(BaseConnector):
    """
    Connector for Instavolt charging network.

    Instavolt operates ~1,500 chargers across the UK,
    with a focus on convenient retail locations.
    Most are 50-125kW DC rapid chargers.
    """

    cpo_slug = "instavolt"
    cpo_name = "Instavolt"
    base_url = "https://api.instavolt.co.uk"

    STATUS_MAP = {
        "available": StatusEnum.AVAILABLE,
        "Available": StatusEnum.AVAILABLE,
        "charging": StatusEnum.CHARGING,
        "Charging": StatusEnum.CHARGING,
        "occupied": StatusEnum.OCCUPIED,
        "Occupied": StatusEnum.OCCUPIED,
        "faulted": StatusEnum.OUT_OF_SERVICE,
        "Faulted": StatusEnum.OUT_OF_SERVICE,
        "offline": StatusEnum.OFFLINE,
        "Offline": StatusEnum.OFFLINE,
        "out_of_service": StatusEnum.OUT_OF_SERVICE,
        "unavailable": StatusEnum.OUT_OF_SERVICE,
    }

    async def fetch_sites(self) -> FetchResult:
        """Fetch Instavolt locations."""
        try:
            # Instavolt map API
            url = f"{self.base_url}/v1/chargers"

            data, raw_response = await self.get(url)

            if not data:
                # Alternative endpoint
                url = "https://www.instavolt.co.uk/api/locations"
                data, raw_response = await self.get(url)

            if not data:
                return FetchResult(
                    cpo_slug=self.cpo_slug,
                    success=False,
                    error="Unable to fetch Instavolt data",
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
            logger.error("Instavolt fetch failed", error=str(e))
            return FetchResult(
                cpo_slug=self.cpo_slug,
                success=False,
                error=str(e),
            )

    def _parse_locations(self, data: dict | list) -> list[SiteData]:
        """Parse Instavolt API response."""
        locations = data.get("data", data.get("chargers", data))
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
                    "Failed to parse Instavolt location",
                    location_id=loc.get("id"),
                    error=str(e),
                )

        return sites

    def _parse_location(self, loc: dict[str, Any]) -> SiteData | None:
        """Parse a single Instavolt location."""
        lat = loc.get("lat") or loc.get("latitude")
        lng = loc.get("lng") or loc.get("longitude")

        if not lat or not lng:
            coords = loc.get("coordinates", loc.get("location", {}))
            lat = coords.get("lat") or coords.get("latitude")
            lng = coords.get("lng") or coords.get("longitude")

        if not lat or not lng:
            return None

        # Instavolt typically has 1-2 chargers per location
        evses = []
        chargers = loc.get("chargers", loc.get("units", []))

        # If no charger data, create from location data
        if not chargers:
            power = loc.get("power", loc.get("maxPower", 50))
            if power > 1000:
                power = power / 1000

            evses.append(
                EVSEData(
                    evse_id=f"{loc.get('id', 'unknown')}-1",
                    external_id=loc.get("id"),
                    max_power_kw=power,
                    power_level=classify_power_level(power),
                    manufacturer="Instavolt",
                    connectors=[
                        ConnectorData(
                            connector_id=f"{loc.get('id', 'unknown')}-CCS",
                            connector_type=ConnectorTypeEnum.CCS,
                            max_power_kw=power,
                            status=self._parse_status(loc),
                        ),
                        ConnectorData(
                            connector_id=f"{loc.get('id', 'unknown')}-CHAdeMO",
                            connector_type=ConnectorTypeEnum.CHADEMO,
                            max_power_kw=min(power, 50),  # CHAdeMO typically 50kW max
                            status=self._parse_status(loc),
                        ),
                    ],
                )
            )
        else:
            for idx, charger in enumerate(chargers):
                evse = self._parse_charger(charger, idx)
                if evse:
                    evses.append(evse)

        return SiteData(
            site_id=str(loc.get("id", "")),
            external_id=loc.get("id"),
            name=loc.get("name", loc.get("siteName", "Instavolt Charger")),
            address=loc.get("address", {}).get("street") or loc.get("address"),
            postcode=loc.get("address", {}).get("postcode") or loc.get("postcode"),
            city=loc.get("address", {}).get("city") or loc.get("city"),
            latitude=float(lat),
            longitude=float(lng),
            site_type=self._determine_site_type(loc),
            operator_name="Instavolt",
            is_24_hours=loc.get("open24h", True),
            evses=evses,
            metadata={
                "siteCode": loc.get("siteCode"),
                "host": loc.get("host"),
            },
        )

    def _determine_site_type(self, loc: dict[str, Any]) -> str:
        """Determine site type from location name/data."""
        name = loc.get("name", "").lower()
        host = loc.get("host", "").lower()

        if any(x in name for x in ["tesco", "lidl", "aldi", "morrisons", "asda"]):
            return "retail"
        elif any(x in name for x in ["costa", "mcdonalds", "starbucks"]):
            return "destination"
        elif "car park" in name or "parking" in name:
            return "car_park"
        else:
            return "retail"  # Instavolt default

    def _parse_charger(self, charger: dict[str, Any], idx: int) -> EVSEData | None:
        """Parse Instavolt charger to EVSE."""
        max_power = charger.get("power", charger.get("maxPower", 50))
        if max_power > 1000:
            max_power = max_power / 1000

        connectors = []

        # Instavolt typically offers CCS + CHAdeMO on same unit
        conn_types = charger.get("connectorTypes", ["CCS", "CHAdeMO"])
        if isinstance(conn_types, str):
            conn_types = [conn_types]

        for conn_type in conn_types:
            conn_power = max_power if "CCS" in conn_type.upper() else min(max_power, 50)
            connectors.append(
                ConnectorData(
                    connector_id=f"{charger.get('id', idx)}-{conn_type}",
                    connector_type=self._map_connector_type(conn_type),
                    max_power_kw=conn_power,
                    status=self._parse_status(charger),
                )
            )

        return EVSEData(
            evse_id=str(charger.get("id", f"evse-{idx}")),
            external_id=charger.get("id"),
            max_power_kw=max_power,
            power_level=classify_power_level(max_power),
            connectors=connectors,
        )

    def _map_connector_type(self, conn_type: str) -> ConnectorTypeEnum:
        """Map connector type to standard enum."""
        if not conn_type:
            return ConnectorTypeEnum.CCS

        conn_type = conn_type.upper().replace("-", "").replace("_", "")
        mapping = {
            "CCS": ConnectorTypeEnum.CCS,
            "CCS2": ConnectorTypeEnum.CCS,
            "CHADEMO": ConnectorTypeEnum.CHADEMO,
        }
        return mapping.get(conn_type, ConnectorTypeEnum.CCS)

    def _parse_status(self, data: dict[str, Any]) -> StatusData:
        """Parse status from charger data."""
        raw_status = data.get("status", data.get("state", "available"))
        status = self.STATUS_MAP.get(raw_status, StatusEnum.UNKNOWN)

        return StatusData(
            connector_id=str(data.get("id", "")),
            status=status,
            raw_status=raw_status,
        )

    async def fetch_status(self) -> FetchResult:
        """Fetch current status for all Instavolt chargers."""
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
