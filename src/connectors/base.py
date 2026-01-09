"""
Base connector class for CPO data fetching.

This module provides:
- Abstract base class defining the connector interface
- Registry for automatic connector discovery
- Common utilities for HTTP requests, rate limiting, and caching
"""

import asyncio
import hashlib
import time
from abc import ABC, abstractmethod
from datetime import datetime, timedelta
from typing import Any, ClassVar, Self

import httpx
import structlog
from cachetools import TTLCache
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from config.settings import get_settings
from src.connectors.schemas import FetchResult, RawResponse, SiteData, StatusData

logger = structlog.get_logger(__name__)


class ConnectorRegistry:
    """
    Registry for CPO connectors.

    Provides automatic discovery and instantiation of connector classes.
    """

    _connectors: ClassVar[dict[str, type["BaseConnector"]]] = {}

    @classmethod
    def register(cls, slug: str) -> type["BaseConnector"]:
        """Decorator to register a connector class."""

        def decorator(connector_cls: type["BaseConnector"]) -> type["BaseConnector"]:
            cls._connectors[slug] = connector_cls
            connector_cls.cpo_slug = slug
            logger.info("Registered connector", cpo_slug=slug, cls=connector_cls.__name__)
            return connector_cls

        return decorator

    @classmethod
    def get(cls, slug: str) -> type["BaseConnector"] | None:
        """Get a connector class by CPO slug."""
        return cls._connectors.get(slug)

    @classmethod
    def get_all(cls) -> dict[str, type["BaseConnector"]]:
        """Get all registered connectors."""
        return cls._connectors.copy()

    @classmethod
    def create(cls, slug: str, **kwargs: Any) -> "BaseConnector":
        """Create a connector instance by CPO slug."""
        connector_cls = cls.get(slug)
        if not connector_cls:
            raise ValueError(f"No connector registered for CPO: {slug}")
        return connector_cls(**kwargs)


class RateLimiter:
    """
    Token bucket rate limiter for polite API access.

    Ensures we don't exceed configured requests per minute.
    """

    def __init__(self, requests_per_minute: int = 30, burst: int = 10):
        self.rate = requests_per_minute / 60.0  # tokens per second
        self.burst = burst
        self.tokens = burst
        self.last_update = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        """Wait until a request token is available."""
        async with self._lock:
            now = time.monotonic()
            elapsed = now - self.last_update
            self.tokens = min(self.burst, self.tokens + elapsed * self.rate)
            self.last_update = now

            if self.tokens < 1:
                wait_time = (1 - self.tokens) / self.rate
                logger.debug("Rate limit: waiting", wait_seconds=wait_time)
                await asyncio.sleep(wait_time)
                self.tokens = 0
            else:
                self.tokens -= 1


class BaseConnector(ABC):
    """
    Abstract base class for CPO data connectors.

    Subclasses must implement:
    - fetch_sites(): Get all sites with EVSEs and connectors
    - fetch_status(): Get current status for all connectors

    The base class provides:
    - HTTP client with rate limiting
    - Caching
    - Retry logic
    - Raw response storage
    """

    # Class attributes - set by registry
    cpo_slug: ClassVar[str] = ""
    cpo_name: ClassVar[str] = ""
    base_url: ClassVar[str] = ""

    # Default configuration
    default_poll_interval: ClassVar[int] = 300  # 5 minutes
    supports_incremental: ClassVar[bool] = False  # Can fetch only changed data?

    def __init__(
        self,
        config: dict[str, Any] | None = None,
        rate_limiter: RateLimiter | None = None,
    ):
        """
        Initialize connector.

        Args:
            config: CPO-specific configuration
            rate_limiter: Shared rate limiter (or creates own)
        """
        self.config = config or {}
        self.settings = get_settings()

        # Rate limiting
        self.rate_limiter = rate_limiter or RateLimiter(
            requests_per_minute=self.settings.ingestion.requests_per_minute,
            burst=self.settings.ingestion.burst_limit,
        )

        # Response cache (5 minute TTL)
        self._cache: TTLCache[str, Any] = TTLCache(maxsize=1000, ttl=300)

        # HTTP client (lazy initialization)
        self._client: httpx.AsyncClient | None = None

        # Metrics
        self.request_count = 0
        self.error_count = 0
        self.last_fetch_time: datetime | None = None

    async def __aenter__(self) -> Self:
        """Async context manager entry."""
        await self._ensure_client()
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        """Async context manager exit."""
        await self.close()

    async def _ensure_client(self) -> httpx.AsyncClient:
        """Ensure HTTP client is initialized."""
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(
                    self.settings.ingestion.request_timeout,
                    connect=10.0,
                ),
                headers={
                    "User-Agent": self.settings.ingestion.user_agent,
                    "Accept": "application/json",
                },
                follow_redirects=True,
            )
        return self._client

    async def close(self) -> None:
        """Close HTTP client."""
        if self._client:
            await self._client.aclose()
            self._client = None

    def _cache_key(self, endpoint: str, params: dict | None = None) -> str:
        """Generate cache key for a request."""
        key_parts = [self.cpo_slug, endpoint]
        if params:
            key_parts.append(hashlib.md5(str(sorted(params.items())).encode()).hexdigest())
        return ":".join(key_parts)

    @retry(
        retry=retry_if_exception_type((httpx.TransportError, httpx.TimeoutException)),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=60),
    )
    async def _request(
        self,
        method: str,
        url: str,
        params: dict | None = None,
        json: dict | None = None,
        headers: dict | None = None,
        use_cache: bool = True,
    ) -> tuple[dict | list | None, RawResponse]:
        """
        Make an HTTP request with rate limiting and caching.

        Returns:
            Tuple of (response_data, raw_response_record)
        """
        # Check cache
        cache_key = self._cache_key(url, params)
        if use_cache and cache_key in self._cache:
            logger.debug("Cache hit", url=url, cpo=self.cpo_slug)
            return self._cache[cache_key], RawResponse(
                cpo_slug=self.cpo_slug,
                endpoint=url,
                response_code=200,
            )

        # Rate limiting
        await self.rate_limiter.acquire()

        client = await self._ensure_client()
        start_time = time.monotonic()

        raw_response = RawResponse(
            cpo_slug=self.cpo_slug,
            endpoint=url,
            timestamp=datetime.utcnow(),
        )

        try:
            self.request_count += 1
            response = await client.request(
                method=method,
                url=url,
                params=params,
                json=json,
                headers=headers,
            )

            duration_ms = int((time.monotonic() - start_time) * 1000)
            raw_response.response_code = response.status_code
            raw_response.duration_ms = duration_ms
            raw_response.response_size_bytes = len(response.content)

            response.raise_for_status()

            data = response.json()
            raw_response.response_body = data

            # Cache successful response
            if use_cache:
                self._cache[cache_key] = data

            logger.debug(
                "Request successful",
                url=url,
                status=response.status_code,
                duration_ms=duration_ms,
                cpo=self.cpo_slug,
            )

            return data, raw_response

        except httpx.HTTPStatusError as e:
            self.error_count += 1
            raw_response.error_message = f"HTTP {e.response.status_code}: {e.response.text[:500]}"
            logger.warning(
                "HTTP error",
                url=url,
                status=e.response.status_code,
                cpo=self.cpo_slug,
            )
            raise

        except Exception as e:
            self.error_count += 1
            raw_response.error_message = str(e)
            logger.error(
                "Request failed",
                url=url,
                error=str(e),
                cpo=self.cpo_slug,
            )
            raise

    async def get(
        self,
        url: str,
        params: dict | None = None,
        headers: dict | None = None,
        use_cache: bool = True,
    ) -> tuple[dict | list | None, RawResponse]:
        """Make a GET request."""
        return await self._request("GET", url, params=params, headers=headers, use_cache=use_cache)

    async def post(
        self,
        url: str,
        json: dict | None = None,
        headers: dict | None = None,
    ) -> tuple[dict | list | None, RawResponse]:
        """Make a POST request."""
        return await self._request("POST", url, json=json, headers=headers, use_cache=False)

    @abstractmethod
    async def fetch_sites(self) -> FetchResult:
        """
        Fetch all charging sites with EVSEs and connectors.

        This method should:
        1. Fetch site/location data from the CPO
        2. Parse and normalise to SiteData objects
        3. Include EVSE and connector details

        Returns:
            FetchResult with sites list
        """
        ...

    @abstractmethod
    async def fetch_status(self) -> FetchResult:
        """
        Fetch current status for all connectors.

        This is typically called more frequently than fetch_sites.

        Returns:
            FetchResult with status_updates list
        """
        ...

    async def fetch_all(self) -> FetchResult:
        """
        Fetch both sites and status in one operation.

        Default implementation calls both methods.
        Override for APIs that return both in one call.
        """
        sites_result = await self.fetch_sites()
        if not sites_result.success:
            return sites_result

        status_result = await self.fetch_status()

        # Merge results
        return FetchResult(
            cpo_slug=self.cpo_slug,
            success=status_result.success,
            sites=sites_result.sites,
            status_updates=status_result.status_updates,
            error=status_result.error,
        )

    def filter_ultra_rapid(self, sites: list[SiteData]) -> list[SiteData]:
        """
        Filter to only include ultra-rapid chargers (>=100kW).

        Creates new site objects with filtered EVSEs/connectors.
        """
        filtered_sites = []

        for site in sites:
            filtered_evses = []

            for evse in site.evses:
                # Filter connectors >= 100kW
                ultra_rapid_connectors = [
                    c for c in evse.connectors if c.max_power_kw >= 100
                ]

                if ultra_rapid_connectors:
                    # Create new EVSE with only ultra-rapid connectors
                    filtered_evse = evse.model_copy(
                        update={"connectors": ultra_rapid_connectors}
                    )
                    filtered_evses.append(filtered_evse)

            if filtered_evses:
                # Create new site with only EVSEs that have ultra-rapid
                filtered_site = site.model_copy(update={"evses": filtered_evses})
                filtered_sites.append(filtered_site)

        return filtered_sites

    def health_check(self) -> dict[str, Any]:
        """Return connector health status."""
        return {
            "cpo_slug": self.cpo_slug,
            "cpo_name": self.cpo_name,
            "request_count": self.request_count,
            "error_count": self.error_count,
            "error_rate": (
                self.error_count / self.request_count if self.request_count > 0 else 0
            ),
            "last_fetch": self.last_fetch_time.isoformat() if self.last_fetch_time else None,
            "cache_size": len(self._cache),
        }
