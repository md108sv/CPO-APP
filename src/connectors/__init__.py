"""
CPO Connectors Package.

This package contains the base connector class and CPO-specific implementations
for fetching charger status data from various UK charge point operators.
"""

from src.connectors.base import BaseConnector, ConnectorRegistry
from src.connectors.schemas import (
    ConnectorData,
    EVSEData,
    RawResponse,
    SiteData,
    StatusData,
)

__all__ = [
    "BaseConnector",
    "ConnectorRegistry",
    "SiteData",
    "EVSEData",
    "ConnectorData",
    "StatusData",
    "RawResponse",
]
