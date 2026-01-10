"""
UK CPO Endpoint Registry and Discovery

This module contains known and suspected public API endpoints for UK CPOs.
Endpoints are discovered by inspecting network traffic on public charger maps.

IMPORTANT: Only use publicly accessible, unauthenticated endpoints.
"""

from dataclasses import dataclass, field
from typing import Optional
from enum import Enum


class EndpointType(Enum):
    """Type of data returned by endpoint."""
    STATIC_LOCATIONS = "static_locations"  # Site metadata, rarely changes
    LIVE_STATUS = "live_status"  # Real-time connector status
    COMBINED = "combined"  # Both location and status in one call


class DataFormat(Enum):
    """Response format."""
    JSON = "json"
    GEOJSON = "geojson"
    XML = "xml"
    GRAPHQL = "graphql"


@dataclass
class CPOEndpoint:
    """Configuration for a CPO's public API endpoint."""
    cpo_name: str
    cpo_slug: str
    endpoint_url: str
    endpoint_type: EndpointType
    data_format: DataFormat

    # Request configuration
    method: str = "GET"
    headers: dict = field(default_factory=dict)
    params: dict = field(default_factory=dict)
    body: Optional[str] = None  # For POST/GraphQL

    # Polling configuration
    poll_interval_seconds: int = 300  # 5 minutes default
    requires_bounds: bool = False  # Some APIs need map bounds

    # Response parsing
    locations_path: str = ""  # JSONPath to locations array
    status_path: str = ""  # JSONPath to status data
    evse_id_field: str = "id"
    status_field: str = "status"
    lat_field: str = "latitude"
    lon_field: str = "longitude"

    # Status mapping (CPO status value -> normalized status)
    status_mapping: dict = field(default_factory=lambda: {
        "available": "available",
        "occupied": "occupied",
        "charging": "occupied",
        "in_use": "occupied",
        "out_of_service": "out_of_service",
        "offline": "offline",
        "unknown": "unknown",
    })

    # Metadata
    verified: bool = False
    last_verified: Optional[str] = None
    notes: str = ""


# =============================================================================
# KNOWN PUBLIC ENDPOINTS
# These are discovered through browser network inspection of public charger maps
# =============================================================================

KNOWN_ENDPOINTS: list[CPOEndpoint] = [

    # -------------------------------------------------------------------------
    # Open Charge Map - Community Database (Verified Public API)
    # https://openchargemap.org/site/develop/api
    # -------------------------------------------------------------------------
    CPOEndpoint(
        cpo_name="Open Charge Map",
        cpo_slug="openchargemap",
        endpoint_url="https://api.openchargemap.io/v3/poi/",
        endpoint_type=EndpointType.COMBINED,
        data_format=DataFormat.JSON,
        params={
            "output": "json",
            "countrycode": "GB",
            "maxresults": 5000,
            "compact": "true",
            "verbose": "false",
            "minpowerkw": 100,  # Ultra-rapid only
        },
        poll_interval_seconds=600,  # 10 minutes - they request considerate usage
        locations_path="$",  # Root is array
        evse_id_field="ID",
        status_field="StatusType.Title",
        lat_field="AddressInfo.Latitude",
        lon_field="AddressInfo.Longitude",
        status_mapping={
            "Available": "available",
            "Operational": "available",
            "In Use": "occupied",
            "Not Operational": "out_of_service",
            "Unknown": "unknown",
            "Planned For Future Date": "unknown",
        },
        verified=True,
        last_verified="2025-01-01",
        notes="Official public API. Rate limit: be considerate. Has some live status from community reports.",
    ),

    # -------------------------------------------------------------------------
    # UK National Chargepoint Registry (Government Open Data)
    # https://www.gov.uk/guidance/find-and-use-data-on-public-electric-vehicle-chargepoints
    # -------------------------------------------------------------------------
    CPOEndpoint(
        cpo_name="UK National Chargepoint Registry",
        cpo_slug="uk-ncr",
        endpoint_url="https://chargepoints.dft.gov.uk/api/retrieve/registry/format/json",
        endpoint_type=EndpointType.STATIC_LOCATIONS,
        data_format=DataFormat.JSON,
        poll_interval_seconds=86400,  # Daily - static registry data
        locations_path="$.ChargeDevice",
        evse_id_field="ChargeDeviceId",
        lat_field="ChargeDeviceLocation.Latitude",
        lon_field="ChargeDeviceLocation.Longitude",
        verified=True,
        last_verified="2025-01-01",
        notes="Government registry. No live status. Good for baseline location data.",
    ),
]


# =============================================================================
# SUSPECTED ENDPOINTS - Require Local Verification
# These patterns are commonly used but need browser inspection to confirm
# =============================================================================

SUSPECTED_ENDPOINTS: list[dict] = [
    {
        "cpo_name": "Gridserve",
        "map_url": "https://www.gridserve.com/find-a-site/",
        "suspected_patterns": [
            "https://www.gridserve.com/api/locations",
            "https://www.gridserve.com/api/chargers",
            "https://api.gridserve.com/v1/locations",
            "https://api.gridserve.com/v1/sites",
        ],
        "discovery_notes": """
        1. Open https://www.gridserve.com/find-a-site/ in Chrome
        2. Open DevTools (F12) → Network tab
        3. Filter by 'XHR' or 'Fetch'
        4. Refresh page and watch for JSON requests
        5. Click on markers to trigger status requests
        6. Look for endpoints returning charger data
        """,
    },
    {
        "cpo_name": "BP Pulse",
        "map_url": "https://www.bp.com/en_gb/united-kingdom/home/products-and-services/bp-pulse.html",
        "suspected_patterns": [
            "https://bppulse.co.uk/api/chargepoints",
            "https://api.bppulse.co.uk/chargepoints",
            "https://chargepoints.bppulse.co.uk/api/v1/locations",
            # BP Pulse uses a third-party map provider
            "https://*/api/chargers*",
        ],
        "discovery_notes": """
        1. Navigate to BP Pulse charger map
        2. Note: They may use embedded iframes from third-party providers
        3. Check for requests to chargepoint-related domains
        4. Status data often loaded on marker click
        """,
    },
    {
        "cpo_name": "Pod Point",
        "map_url": "https://pod-point.com/find-a-charger",
        "suspected_patterns": [
            "https://pod-point.com/api/locations",
            "https://api.pod-point.com/v1/pods",
            "https://api.pod-point.com/v1/chargepoints",
        ],
        "discovery_notes": """
        1. Open Pod Point charger finder
        2. Initial load often fetches all UK locations
        3. Status may be fetched per-location on click
        """,
    },
    {
        "cpo_name": "Osprey",
        "map_url": "https://ospreycharging.co.uk/locations/",
        "suspected_patterns": [
            "https://ospreycharging.co.uk/api/locations",
            "https://api.ospreycharging.co.uk/locations",
            "https://ospreycharging.co.uk/wp-json/*/locations",  # WordPress REST API
        ],
        "discovery_notes": """
        1. Osprey uses WordPress - check for wp-json endpoints
        2. May have custom REST API for charger data
        """,
    },
    {
        "cpo_name": "InstaVolt",
        "map_url": "https://instavolt.co.uk/find-an-instavolt/",
        "suspected_patterns": [
            "https://instavolt.co.uk/api/chargers",
            "https://api.instavolt.co.uk/locations",
            "https://instavolt.co.uk/wp-json/*/locations",
        ],
        "discovery_notes": """
        1. InstaVolt has a simple charger finder
        2. Check for AJAX requests on map interaction
        """,
    },
    {
        "cpo_name": "Ionity",
        "map_url": "https://ionity.eu/en/network/map",
        "suspected_patterns": [
            "https://ionity.eu/api/locations",
            "https://api.ionity.eu/v1/stations",
            "https://ionity.eu/graphql",  # They may use GraphQL
        ],
        "discovery_notes": """
        1. Ionity has a sophisticated map interface
        2. May use GraphQL for data fetching
        3. Check for both REST and GraphQL endpoints
        4. Status updates may be WebSocket-based
        """,
    },
    {
        "cpo_name": "Tesla Supercharger",
        "map_url": "https://www.tesla.com/en_gb/findus",
        "suspected_patterns": [
            "https://www.tesla.com/cua-api/supercharger",
            "https://www.tesla.com/all-locations",
            "https://api.tesla.com/supercharger/v3/locations",
        ],
        "discovery_notes": """
        1. Tesla has opened some superchargers to non-Tesla vehicles
        2. Their map data is often embedded in page HTML
        3. Check for JSON embedded in script tags
        4. Live status requires Tesla account for most data
        """,
    },
    {
        "cpo_name": "GeniePoint (Engie)",
        "map_url": "https://www.geniepoint.co.uk/find-chargepoint",
        "suspected_patterns": [
            "https://www.geniepoint.co.uk/api/chargepoints",
            "https://api.geniepoint.co.uk/locations",
        ],
        "discovery_notes": """
        1. GeniePoint network owned by Engie
        2. Check for standard REST API patterns
        """,
    },
    {
        "cpo_name": "Shell Recharge",
        "map_url": "https://shellrecharge.com/en-gb/solutions/charging-on-the-go",
        "suspected_patterns": [
            "https://shellrecharge.com/api/locations",
            "https://api.shell.com/recharge/locations",
            "https://*/emsp/*/locations",  # OCPI-style
        ],
        "discovery_notes": """
        1. Shell Recharge includes former NewMotion network
        2. May expose OCPI-style endpoints
        3. Check for authenticated vs public endpoints
        """,
    },
    {
        "cpo_name": "MFG EV Power",
        "map_url": "https://moto-way.com/ev-charging/",
        "suspected_patterns": [
            "https://moto-way.com/api/chargers",
            "https://api.mfgevpower.com/locations",
        ],
        "discovery_notes": """
        1. Motor Fuel Group operates forecourt chargers
        2. Often partnered with other CPOs for hardware
        """,
    },
    {
        "cpo_name": "Fastned",
        "map_url": "https://fastnedcharging.com/en/locations",
        "suspected_patterns": [
            "https://fastnedcharging.com/api/locations",
            "https://api.fastned.nl/v1/locations",
            "https://api.fastnedcharging.com/locations",
        ],
        "discovery_notes": """
        1. Dutch company with UK expansion
        2. Check for both .nl and .com API domains
        """,
    },
]


def get_verified_endpoints() -> list[CPOEndpoint]:
    """Return only verified, working endpoints."""
    return [ep for ep in KNOWN_ENDPOINTS if ep.verified]


def get_all_endpoints() -> list[CPOEndpoint]:
    """Return all known endpoints."""
    return KNOWN_ENDPOINTS


def get_suspected_endpoints() -> list[dict]:
    """Return suspected endpoints that need verification."""
    return SUSPECTED_ENDPOINTS
