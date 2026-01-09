"""
National Chargepoint Registry (NCR) connector.

The NCR is the UK government's official database of public EV charge points.
CPOs are legally required to submit data to the registry.

Data sources:
- https://chargepoints.dft.gov.uk/ (official portal)
- Open data available via API

This provides a baseline dataset that can be enriched with real-time
status from individual CPO APIs.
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


@ConnectorRegistry.register("ncr")
class NCRConnector(BaseConnector):
    """
    Connector for the UK National Chargepoint Registry.

    The NCR is a statutory requirement under the Public Charge Point
    Regulations 2023. All public chargers must be registered.

    This connector fetches the open dataset which includes:
    - Location data (static)
    - Charger specifications
    - Basic availability (but not real-time)

    Note: NCR does not provide real-time status. Use individual
    CPO connectors for live availability data.
    """

    cpo_slug = "ncr"
    cpo_name = "National Chargepoint Registry"
    base_url = "https://chargepoints.dft.gov.uk/api"

    # NCR status codes
    STATUS_MAP = {
        "In service": StatusEnum.AVAILABLE,
        "Out of service": StatusEnum.OUT_OF_SERVICE,
        "Planned": StatusEnum.INOPERATIVE,
        "Under construction": StatusEnum.INOPERATIVE,
        "Removed": StatusEnum.INOPERATIVE,
        "Unknown": StatusEnum.UNKNOWN,
    }

    async def fetch_sites(self) -> FetchResult:
        """
        Fetch charge points from the National Chargepoint Registry.

        The NCR provides bulk download and API access.
        """
        try:
            # NCR API endpoint
            url = f"{self.base_url}/retrieve/registry/format/json"

            params = {
                "limit": 10000,  # Fetch all
                "country": "UK",
            }

            data, raw_response = await self.get(url, params=params)

            if not data:
                # Alternative: CSV download endpoint
                url = f"{self.base_url}/retrieve/registry/format/json/country/UK"
                data, raw_response = await self.get(url)

            if not data:
                return FetchResult(
                    cpo_slug=self.cpo_slug,
                    success=False,
                    error="Unable to fetch NCR data",
                    raw_response=raw_response,
                )

            sites = self._parse_registry(data)
            sites = self.filter_ultra_rapid(sites)

            self.last_fetch_time = datetime.utcnow()

            return FetchResult(
                cpo_slug=self.cpo_slug,
                success=True,
                sites=sites,
                raw_response=raw_response,
            )

        except Exception as e:
            logger.error("NCR fetch failed", error=str(e))
            return FetchResult(
                cpo_slug=self.cpo_slug,
                success=False,
                error=str(e),
            )

    def _parse_registry(self, data: dict | list) -> list[SiteData]:
        """Parse NCR registry data."""
        # NCR returns ChargeDevices with nested connector info
        charge_devices = data
        if isinstance(data, dict):
            charge_devices = data.get("ChargeDevice", data.get("chargeDevices", []))

        # Group by location (multiple devices can share a location)
        locations: dict[str, list[dict]] = {}

        for device in charge_devices:
            # Create location key from coordinates
            loc = device.get("ChargeDeviceLocation", {})
            lat = loc.get("Latitude")
            lng = loc.get("Longitude")

            if not lat or not lng:
                continue

            loc_key = f"{lat:.5f},{lng:.5f}"

            if loc_key not in locations:
                locations[loc_key] = []
            locations[loc_key].append(device)

        # Convert grouped locations to sites
        sites = []
        for loc_key, devices in locations.items():
            try:
                site = self._create_site_from_devices(devices)
                if site:
                    sites.append(site)
            except Exception as e:
                logger.warning(
                    "Failed to parse NCR location",
                    location=loc_key,
                    error=str(e),
                )

        return sites

    def _create_site_from_devices(self, devices: list[dict]) -> SiteData | None:
        """Create a site from grouped charge devices."""
        if not devices:
            return None

        # Use first device for location info
        first = devices[0]
        loc = first.get("ChargeDeviceLocation", {})

        lat = loc.get("Latitude")
        lng = loc.get("Longitude")

        if not lat or not lng:
            return None

        # Aggregate EVSEs from all devices
        evses = []
        for device in devices:
            evse = self._parse_device(device)
            if evse:
                evses.append(evse)

        if not evses:
            return None

        # Address from first device
        address = loc.get("Address", {})

        # Determine CPO from device info
        cpo_name = first.get("DeviceOwner", {}).get("OrganisationName", "Unknown")

        return SiteData(
            site_id=first.get("ChargeDeviceId", ""),
            external_id=first.get("ChargeDeviceId"),
            name=first.get("ChargeDeviceName", loc.get("LocationShortDescription", "Unknown")),
            address=self._format_address(address),
            postcode=address.get("PostCode"),
            city=address.get("PostTown"),
            county=address.get("County"),
            latitude=float(lat),
            longitude=float(lng),
            site_type=self._determine_site_type(first),
            operator_name=cpo_name,
            is_24_hours=first.get("Accessible24Hours"),
            evses=evses,
            metadata={
                "ncr_id": first.get("ChargeDeviceId"),
                "device_owner": cpo_name,
                "attribution": first.get("Attribution"),
                "date_updated": first.get("DateUpdated"),
            },
        )

    def _format_address(self, address: dict[str, Any]) -> str:
        """Format address components into string."""
        parts = [
            address.get("Street"),
            address.get("PostTown"),
            address.get("County"),
            address.get("PostCode"),
        ]
        return ", ".join(p for p in parts if p)

    def _determine_site_type(self, device: dict[str, Any]) -> str:
        """Determine site type from NCR data."""
        loc = device.get("ChargeDeviceLocation", {})
        loc_type = loc.get("LocationType", "").lower()
        name = device.get("ChargeDeviceName", "").lower()

        if "motorway" in loc_type or "services" in name:
            return "motorway_services"
        elif "forecourt" in loc_type or "fuel" in loc_type:
            return "forecourt"
        elif "retail" in loc_type or "car park" in loc_type:
            return "retail"
        elif "hotel" in loc_type or "restaurant" in loc_type:
            return "destination"
        else:
            return "public"

    def _parse_device(self, device: dict[str, Any]) -> EVSEData | None:
        """Parse NCR ChargeDevice to EVSE."""
        connectors_data = device.get("Connector", [])
        if isinstance(connectors_data, dict):
            connectors_data = [connectors_data]

        connectors = []
        max_power = 0

        for idx, conn in enumerate(connectors_data):
            connector = self._parse_connector(conn, device.get("ChargeDeviceId", ""), idx)
            if connector:
                connectors.append(connector)
                max_power = max(max_power, connector.max_power_kw)

        if not connectors:
            return None

        return EVSEData(
            evse_id=device.get("ChargeDeviceId", ""),
            external_id=device.get("ChargeDeviceId"),
            max_power_kw=max_power,
            power_level=classify_power_level(max_power),
            manufacturer=device.get("DeviceManufacturer"),
            model=device.get("DeviceModel"),
            connectors=connectors,
            metadata={
                "ncr_status": device.get("ChargeDeviceStatus"),
                "publish_status": device.get("PublishStatus"),
            },
        )

    def _parse_connector(
        self, conn: dict[str, Any], device_id: str, idx: int
    ) -> ConnectorData | None:
        """Parse NCR connector data."""
        # Power calculation
        rated_output = conn.get("RatedOutputkW")
        voltage = conn.get("RatedOutputVoltage")
        current = conn.get("RatedOutputCurrent")

        if rated_output:
            max_power = float(rated_output)
        elif voltage and current:
            max_power = (float(voltage) * float(current)) / 1000
        else:
            max_power = 0

        if max_power <= 0:
            return None

        connector_type = self._map_connector_type(conn.get("ConnectorType", ""))

        # NCR provides device status, not real-time connector status
        status = StatusData(
            connector_id=f"{device_id}-{idx + 1}",
            status=StatusEnum.UNKNOWN,  # NCR doesn't have real-time status
            raw_status=conn.get("ChargePointStatus", "Unknown"),
        )

        return ConnectorData(
            connector_id=f"{device_id}-{idx + 1}",
            external_id=conn.get("ConnectorId"),
            connector_type=connector_type,
            max_power_kw=max_power,
            max_voltage=int(voltage) if voltage else None,
            max_amperage=int(current) if current else None,
            status=status,
        )

    def _map_connector_type(self, conn_type: str) -> ConnectorTypeEnum:
        """Map NCR connector type to standard enum."""
        if not conn_type:
            return ConnectorTypeEnum.UNKNOWN

        conn_type = conn_type.lower()

        # NCR uses verbose connector type descriptions
        if "ccs" in conn_type or "combo" in conn_type:
            return ConnectorTypeEnum.CCS
        elif "chademo" in conn_type:
            return ConnectorTypeEnum.CHADEMO
        elif "type 2" in conn_type or "type2" in conn_type:
            return ConnectorTypeEnum.TYPE2
        elif "tesla" in conn_type:
            return ConnectorTypeEnum.TESLA
        else:
            return ConnectorTypeEnum.UNKNOWN

    async def fetch_status(self) -> FetchResult:
        """
        NCR does not provide real-time status.

        Returns sites with UNKNOWN status.
        For real-time status, use individual CPO connectors.
        """
        logger.warning(
            "NCR does not provide real-time status data. "
            "Use individual CPO connectors for live availability."
        )

        result = await self.fetch_sites()

        if result.success:
            # All statuses will be UNKNOWN
            status_updates = []
            for site in result.sites:
                for evse in site.evses:
                    for connector in evse.connectors:
                        if connector.status:
                            status_updates.append(connector.status)

            result.status_updates = status_updates

        return result
