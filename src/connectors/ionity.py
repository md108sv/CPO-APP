"""
Ionity connector.

Ionity operates a pan-European network of ultra-rapid chargers,
typically located at motorway services with 350kW HPC chargers.

Data sources:
- Ionity provides a public API used by their mobile app and map
- They also support OCPI for roaming partners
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


@ConnectorRegistry.register("ionity")
class IonityConnector(BaseConnector):
    """
    Connector for Ionity High Power Charging network.

    Ionity has ~50 UK sites with 350kW HPC chargers,
    primarily at motorway services and major routes.
    """

    cpo_slug = "ionity"
    cpo_name = "Ionity"
    base_url = "https://api.ionity.eu"

    # Ionity uses standard OCPI-style statuses
    STATUS_MAP = {
        "AVAILABLE": StatusEnum.AVAILABLE,
        "OCCUPIED": StatusEnum.OCCUPIED,
        "CHARGING": StatusEnum.CHARGING,
        "RESERVED": StatusEnum.RESERVED,
        "OUT_OF_ORDER": StatusEnum.OUT_OF_SERVICE,
        "UNAVAILABLE": StatusEnum.OUT_OF_SERVICE,
        "UNKNOWN": StatusEnum.UNKNOWN,
    }

    async def fetch_sites(self) -> FetchResult:
        """
        Fetch Ionity locations from their public API.

        The API is discovered from the Ionity mobile app / website.
        """
        try:
            # Ionity public map API endpoint
            url = f"{self.base_url}/v1/stations"

            # Filter for UK sites (country code GB)
            params = {
                "country": "GB",
                "includeStatus": "true",
            }

            data, raw_response = await self.get(url, params=params)

            if not data:
                # Alternative endpoint from web map
                url = "https://ionity.eu/api/stations/uk"
                data, raw_response = await self.get(url)

            if not data:
                return FetchResult(
                    cpo_slug=self.cpo_slug,
                    success=False,
                    error="Unable to fetch Ionity data",
                    raw_response=raw_response,
                )

            sites = self._parse_stations(data)
            # All Ionity chargers are ultra-rapid by design (350kW)

            self.last_fetch_time = datetime.utcnow()

            return FetchResult(
                cpo_slug=self.cpo_slug,
                success=True,
                sites=sites,
                raw_response=raw_response,
            )

        except Exception as e:
            logger.error("Ionity fetch failed", error=str(e))
            return FetchResult(
                cpo_slug=self.cpo_slug,
                success=False,
                error=str(e),
            )

    def _parse_stations(self, data: dict | list) -> list[SiteData]:
        """Parse Ionity API response."""
        stations = data.get("stations", data.get("data", data)) if isinstance(data, dict) else data
        sites = []

        for station in stations:
            try:
                site = self._parse_station(station)
                if site:
                    sites.append(site)
            except Exception as e:
                logger.warning(
                    "Failed to parse Ionity station",
                    station_id=station.get("id"),
                    error=str(e),
                )

        return sites

    def _parse_station(self, station: dict[str, Any]) -> SiteData | None:
        """Parse a single Ionity station."""
        # Coordinates
        location = station.get("location", station.get("coordinates", {}))
        lat = location.get("latitude") or station.get("lat")
        lng = location.get("longitude") or station.get("lng")

        if not lat or not lng:
            return None

        # Parse charge points
        evses = []
        charge_points = station.get("chargePoints", station.get("evses", []))

        for idx, cp in enumerate(charge_points):
            evse = self._parse_charge_point(cp, idx)
            if evse:
                evses.append(evse)

        # Address components
        address_data = station.get("address", {})

        return SiteData(
            site_id=str(station.get("id", station.get("stationId", ""))),
            external_id=station.get("id") or station.get("stationId"),
            name=station.get("name", "Ionity Station"),
            address=address_data.get("street") or station.get("address"),
            postcode=address_data.get("postalCode") or station.get("postcode"),
            city=address_data.get("city") or station.get("city"),
            latitude=float(lat),
            longitude=float(lng),
            site_type="motorway_services",  # Ionity primarily at services
            operator_name="Ionity",
            is_24_hours=station.get("is24Hours", True),
            evses=evses,
            metadata={
                "brand": "Ionity HPC",
                "stationCode": station.get("stationCode"),
                "operator": station.get("operator"),
                "openingHours": station.get("openingHours"),
            },
        )

    def _parse_charge_point(self, cp: dict[str, Any], idx: int) -> EVSEData | None:
        """Parse Ionity charge point to EVSE."""
        # Ionity chargers are standardised at 350kW
        max_power = cp.get("maxPower", 350)

        connectors = []
        connector_data = cp.get("connectors", [])

        # Ionity typically has CCS only
        if not connector_data:
            connectors.append(
                ConnectorData(
                    connector_id=f"{cp.get('id', idx)}-CCS",
                    external_id=cp.get("id"),
                    connector_type=ConnectorTypeEnum.CCS,
                    max_power_kw=max_power,
                    max_voltage=920,  # Standard Ionity voltage
                    max_amperage=500,
                    status=self._parse_status(cp),
                )
            )
        else:
            for cidx, conn in enumerate(connector_data):
                connectors.append(
                    ConnectorData(
                        connector_id=f"{cp.get('id', idx)}-{cidx + 1}",
                        external_id=conn.get("id"),
                        connector_type=self._map_connector_type(conn.get("standard", "CCS")),
                        max_power_kw=conn.get("maxPower", max_power),
                        max_voltage=conn.get("maxVoltage", 920),
                        max_amperage=conn.get("maxAmperage", 500),
                        status=self._parse_status(conn),
                    )
                )

        return EVSEData(
            evse_id=str(cp.get("id", f"evse-{idx}")),
            external_id=cp.get("id") or cp.get("evseId"),
            serial_number=cp.get("serialNumber"),
            max_power_kw=max_power,
            power_level=classify_power_level(max_power),
            manufacturer="ABB",  # Most Ionity chargers are ABB Terra HP
            model="Terra HP",
            connectors=connectors,
            metadata={
                "chargerNumber": cp.get("chargerNumber"),
                "displayId": cp.get("displayId"),
            },
        )

    def _map_connector_type(self, conn_type: str) -> ConnectorTypeEnum:
        """Map Ionity connector type to standard enum."""
        conn_type = conn_type.upper().replace("-", "").replace("_", "")
        mapping = {
            "CCS": ConnectorTypeEnum.CCS,
            "CCS2": ConnectorTypeEnum.CCS,
            "CHADEMO": ConnectorTypeEnum.CHADEMO,
        }
        return mapping.get(conn_type, ConnectorTypeEnum.CCS)

    def _parse_status(self, data: dict[str, Any]) -> StatusData:
        """Parse status from charge point or connector data."""
        raw_status = data.get("status", data.get("state", "UNKNOWN"))
        status = self.STATUS_MAP.get(raw_status.upper(), StatusEnum.UNKNOWN)

        return StatusData(
            connector_id=str(data.get("id", "")),
            status=status,
            raw_status=raw_status,
            power_kw=data.get("currentPower"),
            soc_percent=data.get("soc"),
        )

    async def fetch_status(self) -> FetchResult:
        """Fetch current status for all Ionity chargers."""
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
