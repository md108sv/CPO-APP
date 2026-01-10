"""Endpoint discovery tools for UK CPO public APIs."""

from .endpoints import (
    CPOEndpoint,
    EndpointType,
    DataFormat,
    KNOWN_ENDPOINTS,
    SUSPECTED_ENDPOINTS,
    get_verified_endpoints,
    get_all_endpoints,
    get_suspected_endpoints,
)

__all__ = [
    "CPOEndpoint",
    "EndpointType",
    "DataFormat",
    "KNOWN_ENDPOINTS",
    "SUSPECTED_ENDPOINTS",
    "get_verified_endpoints",
    "get_all_endpoints",
    "get_suspected_endpoints",
]
