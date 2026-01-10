"""
Status Collector

Polls CPO endpoints and stores status snapshots.
"""

import json
import time
import logging
import threading
from datetime import datetime, timezone
from dataclasses import dataclass, field
from typing import Optional, Callable
from pathlib import Path
import httpx

from ..discovery.endpoints import CPOEndpoint, EndpointType, get_verified_endpoints

logger = logging.getLogger(__name__)


@dataclass
class CollectorConfig:
    """Configuration for the status collector."""

    # Polling settings
    default_interval_seconds: int = 300  # 5 minutes
    min_interval_seconds: int = 60  # 1 minute minimum
    max_interval_seconds: int = 900  # 15 minutes maximum

    # Backoff settings
    backoff_multiplier: float = 2.0
    max_consecutive_failures: int = 5
    reset_backoff_after_success: bool = True

    # Request settings
    request_timeout_seconds: float = 30.0
    user_agent: str = "EVChargerResearch/1.0 (academic research)"

    # Storage settings
    storage_path: str = "data/snapshots"
    max_snapshots_per_file: int = 1000
    compress_old_snapshots: bool = True

    # Rate limiting
    requests_per_minute: int = 10  # Global rate limit across all endpoints
    respect_retry_after: bool = True


@dataclass
class EndpointState:
    """Runtime state for an endpoint."""
    endpoint: CPOEndpoint
    current_interval: int = 300
    consecutive_failures: int = 0
    last_success: Optional[datetime] = None
    last_attempt: Optional[datetime] = None
    last_error: Optional[str] = None
    total_requests: int = 0
    total_successes: int = 0
    is_active: bool = True


class StatusCollector:
    """
    Collects charger status from multiple CPO endpoints.

    Usage:
        collector = StatusCollector(config)
        collector.add_endpoint(endpoint)
        collector.start()  # Runs in background
        ...
        collector.stop()
    """

    HEADERS = {
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-GB,en;q=0.9",
        "Cache-Control": "no-cache",
    }

    def __init__(self, config: CollectorConfig = None, storage=None):
        self.config = config or CollectorConfig()
        self.storage = storage
        self.endpoints: dict[str, EndpointState] = {}
        self._client: Optional[httpx.Client] = None
        self._running = False
        self._threads: list[threading.Thread] = []
        self._lock = threading.Lock()
        self._rate_limiter = RateLimiter(self.config.requests_per_minute)

        # Callbacks
        self.on_snapshot: Optional[Callable] = None
        self.on_error: Optional[Callable] = None

    def add_endpoint(self, endpoint: CPOEndpoint):
        """Add an endpoint to the collector."""
        state = EndpointState(
            endpoint=endpoint,
            current_interval=endpoint.poll_interval_seconds,
        )
        self.endpoints[endpoint.cpo_slug] = state
        logger.info(f"Added endpoint: {endpoint.cpo_name} ({endpoint.endpoint_url})")

    def add_verified_endpoints(self):
        """Add all verified endpoints from the registry."""
        for endpoint in get_verified_endpoints():
            self.add_endpoint(endpoint)

    def _get_client(self) -> httpx.Client:
        """Get or create HTTP client."""
        if self._client is None:
            self._client = httpx.Client(
                timeout=self.config.request_timeout_seconds,
                follow_redirects=True,
                headers={
                    **self.HEADERS,
                    "User-Agent": self.config.user_agent,
                },
            )
        return self._client

    def poll_endpoint(self, slug: str) -> Optional[dict]:
        """
        Poll a single endpoint and return the response data.
        Updates endpoint state based on result.
        """
        if slug not in self.endpoints:
            logger.error(f"Unknown endpoint: {slug}")
            return None

        state = self.endpoints[slug]
        endpoint = state.endpoint

        # Rate limiting
        self._rate_limiter.wait()

        state.last_attempt = datetime.now(timezone.utc)
        state.total_requests += 1

        try:
            client = self._get_client()

            if endpoint.method.upper() == "GET":
                response = client.get(
                    endpoint.endpoint_url,
                    params=endpoint.params or None,
                    headers=endpoint.headers or None,
                )
            elif endpoint.method.upper() == "POST":
                response = client.post(
                    endpoint.endpoint_url,
                    params=endpoint.params or None,
                    headers=endpoint.headers or None,
                    content=endpoint.body,
                )
            else:
                raise ValueError(f"Unsupported method: {endpoint.method}")

            # Handle rate limiting
            if response.status_code == 429:
                retry_after = int(response.headers.get("Retry-After", 60))
                state.current_interval = min(
                    state.current_interval * self.config.backoff_multiplier,
                    self.config.max_interval_seconds,
                )
                state.last_error = f"Rate limited (retry after {retry_after}s)"
                state.consecutive_failures += 1
                logger.warning(f"{endpoint.cpo_name}: Rate limited, backing off to {state.current_interval}s")
                return None

            # Handle auth errors
            if response.status_code in (401, 403):
                state.is_active = False
                state.last_error = "Authentication required - endpoint deactivated"
                logger.error(f"{endpoint.cpo_name}: Auth required, deactivating endpoint")
                if self.on_error:
                    self.on_error(slug, state.last_error)
                return None

            # Handle other errors
            if response.status_code != 200:
                state.consecutive_failures += 1
                state.last_error = f"HTTP {response.status_code}"
                self._apply_backoff(state)
                return None

            # Success!
            data = response.json()

            state.last_success = datetime.now(timezone.utc)
            state.total_successes += 1
            state.consecutive_failures = 0
            state.last_error = None

            if self.config.reset_backoff_after_success:
                state.current_interval = endpoint.poll_interval_seconds

            # Process and store snapshot
            snapshot = self._create_snapshot(endpoint, data)
            if self.storage:
                self.storage.store_snapshot(snapshot)
            if self.on_snapshot:
                self.on_snapshot(slug, snapshot)

            logger.info(f"{endpoint.cpo_name}: Collected {snapshot.get('record_count', 0)} records")
            return data

        except httpx.TimeoutException:
            state.consecutive_failures += 1
            state.last_error = "Request timeout"
            self._apply_backoff(state)
            logger.warning(f"{endpoint.cpo_name}: Timeout")
            return None

        except httpx.RequestError as e:
            state.consecutive_failures += 1
            state.last_error = str(e)
            self._apply_backoff(state)
            logger.warning(f"{endpoint.cpo_name}: Request error: {e}")
            return None

        except json.JSONDecodeError:
            state.consecutive_failures += 1
            state.last_error = "Invalid JSON response"
            self._apply_backoff(state)
            logger.warning(f"{endpoint.cpo_name}: Invalid JSON")
            return None

    def _apply_backoff(self, state: EndpointState):
        """Apply exponential backoff after failure."""
        if state.consecutive_failures >= self.config.max_consecutive_failures:
            state.is_active = False
            logger.error(f"{state.endpoint.cpo_name}: Max failures reached, deactivating")
            if self.on_error:
                self.on_error(state.endpoint.cpo_slug, "Max failures reached")
            return

        state.current_interval = min(
            state.current_interval * self.config.backoff_multiplier,
            self.config.max_interval_seconds,
        )

    def _create_snapshot(self, endpoint: CPOEndpoint, data: any) -> dict:
        """Create a snapshot from response data."""
        now = datetime.now(timezone.utc)

        # Extract records from response
        records = self._extract_records(endpoint, data)

        # Normalize records
        normalized = []
        for record in records:
            try:
                normalized.append(self._normalize_record(endpoint, record))
            except Exception as e:
                logger.debug(f"Failed to normalize record: {e}")
                continue

        return {
            "cpo_slug": endpoint.cpo_slug,
            "cpo_name": endpoint.cpo_name,
            "captured_at": now.isoformat(),
            "endpoint_type": endpoint.endpoint_type.value,
            "record_count": len(normalized),
            "records": normalized,
            "raw_data": data if len(json.dumps(data)) < 100000 else None,  # Only store if small
        }

    def _extract_records(self, endpoint: CPOEndpoint, data: any) -> list:
        """Extract records array from response based on endpoint config."""
        if isinstance(data, list):
            return data

        if not isinstance(data, dict):
            return []

        # Use configured path if available
        if endpoint.locations_path:
            path = endpoint.locations_path.lstrip("$.")
            parts = path.split(".") if path else []
            current = data
            for part in parts:
                if isinstance(current, dict) and part in current:
                    current = current[part]
                else:
                    break
            if isinstance(current, list):
                return current

        # Try common patterns
        for key in ["data", "results", "items", "locations", "chargers",
                    "stations", "ChargeDevice", "features", "pois"]:
            if key in data and isinstance(data[key], list):
                return data[key]

        return [data]

    def _normalize_record(self, endpoint: CPOEndpoint, record: dict) -> dict:
        """Normalize a record to standard format."""
        def get_nested(obj, path):
            """Get nested value by dot-separated path."""
            parts = path.split(".")
            current = obj
            for part in parts:
                if isinstance(current, dict) and part in current:
                    current = current[part]
                else:
                    return None
            return current

        # Extract fields
        evse_id = get_nested(record, endpoint.evse_id_field) or record.get("id")
        status_raw = get_nested(record, endpoint.status_field) if endpoint.status_field else None
        lat = get_nested(record, endpoint.lat_field)
        lon = get_nested(record, endpoint.lon_field)

        # Normalize status
        status = "unknown"
        if status_raw:
            status_str = str(status_raw).lower()
            for key, value in endpoint.status_mapping.items():
                if key.lower() in status_str:
                    status = value
                    break

        return {
            "evse_id": str(evse_id) if evse_id else None,
            "status": status,
            "status_raw": status_raw,
            "latitude": float(lat) if lat else None,
            "longitude": float(lon) if lon else None,
            "raw": record,
        }

    def _poll_loop(self, slug: str):
        """Polling loop for a single endpoint."""
        while self._running:
            state = self.endpoints.get(slug)
            if not state or not state.is_active:
                break

            self.poll_endpoint(slug)

            # Sleep for the current interval
            time.sleep(state.current_interval)

    def start(self):
        """Start collecting from all active endpoints."""
        if self._running:
            logger.warning("Collector already running")
            return

        self._running = True
        logger.info(f"Starting collector with {len(self.endpoints)} endpoints")

        for slug, state in self.endpoints.items():
            if state.is_active:
                thread = threading.Thread(
                    target=self._poll_loop,
                    args=(slug,),
                    name=f"collector-{slug}",
                    daemon=True,
                )
                thread.start()
                self._threads.append(thread)
                logger.info(f"Started polling thread for {state.endpoint.cpo_name}")

    def stop(self):
        """Stop all collection."""
        logger.info("Stopping collector")
        self._running = False

        for thread in self._threads:
            thread.join(timeout=5.0)

        self._threads.clear()

        if self._client:
            self._client.close()
            self._client = None

    def poll_once(self):
        """Poll all endpoints once (synchronous, for testing)."""
        results = {}
        for slug, state in self.endpoints.items():
            if state.is_active:
                results[slug] = self.poll_endpoint(slug)
        return results

    def get_status(self) -> dict:
        """Get current collector status."""
        return {
            "running": self._running,
            "endpoints": {
                slug: {
                    "cpo_name": state.endpoint.cpo_name,
                    "active": state.is_active,
                    "current_interval": state.current_interval,
                    "consecutive_failures": state.consecutive_failures,
                    "total_requests": state.total_requests,
                    "total_successes": state.total_successes,
                    "last_success": state.last_success.isoformat() if state.last_success else None,
                    "last_error": state.last_error,
                }
                for slug, state in self.endpoints.items()
            },
        }


class RateLimiter:
    """Simple rate limiter."""

    def __init__(self, requests_per_minute: int):
        self.interval = 60.0 / requests_per_minute if requests_per_minute > 0 else 0
        self.last_request = 0.0
        self._lock = threading.Lock()

    def wait(self):
        """Wait until we can make another request."""
        with self._lock:
            now = time.time()
            elapsed = now - self.last_request
            if elapsed < self.interval:
                time.sleep(self.interval - elapsed)
            self.last_request = time.time()
