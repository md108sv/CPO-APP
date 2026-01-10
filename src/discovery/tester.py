"""
Endpoint Testing and Validation

Run this script to test suspected endpoints and validate their usability.
"""

import json
import time
import hashlib
from datetime import datetime
from typing import Optional
from dataclasses import dataclass, asdict
import httpx

from .endpoints import CPOEndpoint, EndpointType, DataFormat, SUSPECTED_ENDPOINTS


@dataclass
class EndpointTestResult:
    """Result of testing an endpoint."""
    url: str
    cpo_name: str
    timestamp: str
    success: bool

    # Response details
    status_code: Optional[int] = None
    response_time_ms: Optional[float] = None
    content_type: Optional[str] = None
    response_size_bytes: Optional[int] = None

    # Data analysis
    is_json: bool = False
    record_count: Optional[int] = None
    has_status_field: bool = False
    has_location_field: bool = False
    sample_record: Optional[dict] = None
    all_fields: Optional[list] = None

    # Usability assessment
    requires_auth: bool = False
    rate_limited: bool = False
    stable_schema: bool = True
    usable: bool = False

    # Error info
    error_message: Optional[str] = None

    def to_dict(self) -> dict:
        return asdict(self)


class EndpointTester:
    """Test and validate CPO API endpoints."""

    # Standard headers to identify ourselves
    HEADERS = {
        "User-Agent": "EVChargerResearch/1.0 (academic research)",
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-GB,en;q=0.9",
    }

    # Keywords indicating status fields
    STATUS_KEYWORDS = ["status", "state", "available", "occupied", "charging", "operational"]
    LOCATION_KEYWORDS = ["lat", "lng", "lon", "latitude", "longitude", "coordinates", "location"]

    def __init__(self, timeout: float = 30.0):
        self.timeout = timeout
        self.client = httpx.Client(timeout=timeout, follow_redirects=True)

    def test_endpoint(self, url: str, cpo_name: str = "Unknown",
                      method: str = "GET", params: dict = None,
                      headers: dict = None, body: str = None) -> EndpointTestResult:
        """
        Test a single endpoint and analyze its response.
        """
        result = EndpointTestResult(
            url=url,
            cpo_name=cpo_name,
            timestamp=datetime.utcnow().isoformat(),
            success=False,
        )

        request_headers = {**self.HEADERS, **(headers or {})}
        start_time = time.time()

        try:
            if method.upper() == "GET":
                response = self.client.get(url, params=params, headers=request_headers)
            elif method.upper() == "POST":
                response = self.client.post(url, params=params, headers=request_headers, content=body)
            else:
                result.error_message = f"Unsupported method: {method}"
                return result

            result.response_time_ms = (time.time() - start_time) * 1000
            result.status_code = response.status_code
            result.content_type = response.headers.get("content-type", "")
            result.response_size_bytes = len(response.content)

            # Check for auth requirements
            if response.status_code in (401, 403):
                result.requires_auth = True
                result.error_message = "Authentication required"
                return result

            # Check for rate limiting
            if response.status_code == 429:
                result.rate_limited = True
                result.error_message = "Rate limited"
                return result

            # Check for success
            if response.status_code != 200:
                result.error_message = f"HTTP {response.status_code}"
                return result

            # Try to parse as JSON
            try:
                data = response.json()
                result.is_json = True
                result.success = True
                self._analyze_json_response(data, result)
            except json.JSONDecodeError:
                result.error_message = "Response is not valid JSON"
                return result

        except httpx.TimeoutException:
            result.error_message = "Request timed out"
        except httpx.RequestError as e:
            result.error_message = f"Request failed: {str(e)}"

        return result

    def _analyze_json_response(self, data: any, result: EndpointTestResult):
        """Analyze JSON response structure."""

        # Handle different response structures
        records = []
        if isinstance(data, list):
            records = data
        elif isinstance(data, dict):
            # Look for common array fields
            for key in ["data", "results", "items", "locations", "chargers",
                        "stations", "ChargeDevice", "features", "pois"]:
                if key in data and isinstance(data[key], list):
                    records = data[key]
                    break
            if not records:
                # Single record or nested structure
                records = [data]

        result.record_count = len(records)

        if records:
            sample = records[0] if isinstance(records[0], dict) else {}
            result.sample_record = self._truncate_sample(sample)
            result.all_fields = self._extract_all_fields(sample)

            # Check for status and location fields
            fields_lower = [f.lower() for f in result.all_fields]
            result.has_status_field = any(
                kw in field for field in fields_lower for kw in self.STATUS_KEYWORDS
            )
            result.has_location_field = any(
                kw in field for field in fields_lower for kw in self.LOCATION_KEYWORDS
            )

        # Determine if usable
        result.usable = (
            result.is_json and
            result.record_count > 0 and
            not result.requires_auth and
            not result.rate_limited and
            result.has_location_field
        )

    def _extract_all_fields(self, obj: dict, prefix: str = "") -> list[str]:
        """Recursively extract all field names from a nested object."""
        fields = []
        for key, value in obj.items():
            full_key = f"{prefix}.{key}" if prefix else key
            fields.append(full_key)
            if isinstance(value, dict):
                fields.extend(self._extract_all_fields(value, full_key))
        return fields

    def _truncate_sample(self, obj: dict, max_depth: int = 2) -> dict:
        """Truncate a sample record for display."""
        if max_depth <= 0:
            return {"...": "truncated"}

        result = {}
        for key, value in list(obj.items())[:20]:  # Max 20 fields
            if isinstance(value, dict):
                result[key] = self._truncate_sample(value, max_depth - 1)
            elif isinstance(value, list):
                if value and isinstance(value[0], dict):
                    result[key] = [self._truncate_sample(value[0], max_depth - 1)]
                else:
                    result[key] = value[:3] if len(value) > 3 else value
            elif isinstance(value, str) and len(value) > 100:
                result[key] = value[:100] + "..."
            else:
                result[key] = value
        return result

    def test_stability(self, url: str, cpo_name: str = "Unknown",
                       calls: int = 3, interval_seconds: float = 60.0) -> dict:
        """
        Test endpoint stability by making multiple calls.
        Returns analysis of schema consistency and response changes.
        """
        results = []
        response_hashes = []
        schemas = []

        for i in range(calls):
            if i > 0:
                print(f"  Waiting {interval_seconds}s before call {i+1}...")
                time.sleep(interval_seconds)

            print(f"  Making call {i+1}/{calls}...")
            result = self.test_endpoint(url, cpo_name)
            results.append(result)

            if result.success and result.sample_record:
                # Hash the response structure (not values)
                schema_hash = hashlib.md5(
                    json.dumps(sorted(result.all_fields or [])).encode()
                ).hexdigest()
                schemas.append(schema_hash)

                # Hash just the field names at top level for comparison
                response_hashes.append(schema_hash)

        # Analyze stability
        unique_schemas = len(set(schemas))
        schema_stable = unique_schemas == 1 if schemas else False

        # Check if data is changing (indicates live data)
        data_changing = len(set(response_hashes)) > 1

        return {
            "url": url,
            "cpo_name": cpo_name,
            "calls_made": len(results),
            "successful_calls": sum(1 for r in results if r.success),
            "schema_stable": schema_stable,
            "unique_schemas": unique_schemas,
            "data_changing": data_changing,
            "avg_response_time_ms": sum(r.response_time_ms or 0 for r in results) / len(results) if results else 0,
            "results": [r.to_dict() for r in results],
        }

    def discover_cpo_endpoints(self, cpo_info: dict) -> list[EndpointTestResult]:
        """
        Test all suspected patterns for a CPO.
        """
        results = []
        cpo_name = cpo_info.get("cpo_name", "Unknown")
        patterns = cpo_info.get("suspected_patterns", [])

        print(f"\n{'='*60}")
        print(f"Testing {cpo_name}")
        print(f"Map URL: {cpo_info.get('map_url', 'N/A')}")
        print(f"{'='*60}")

        for pattern in patterns:
            if "*" in pattern:
                print(f"\n  Skipping wildcard pattern: {pattern}")
                continue

            print(f"\n  Testing: {pattern}")
            result = self.test_endpoint(pattern, cpo_name)

            if result.success:
                print(f"    ✓ Success! {result.record_count} records found")
                print(f"    Response time: {result.response_time_ms:.0f}ms")
                print(f"    Has status: {result.has_status_field}")
                print(f"    Has location: {result.has_location_field}")
                print(f"    Usable: {result.usable}")
            else:
                print(f"    ✗ Failed: {result.error_message}")

            results.append(result)

        return results

    def run_full_discovery(self) -> dict:
        """
        Run discovery on all suspected endpoints.
        Returns comprehensive report.
        """
        print("\n" + "="*60)
        print("UK CPO ENDPOINT DISCOVERY")
        print("="*60)

        all_results = {}
        usable_endpoints = []

        for cpo_info in SUSPECTED_ENDPOINTS:
            results = self.discover_cpo_endpoints(cpo_info)
            all_results[cpo_info["cpo_name"]] = [r.to_dict() for r in results]

            # Collect usable endpoints
            for r in results:
                if r.usable:
                    usable_endpoints.append({
                        "cpo_name": r.cpo_name,
                        "url": r.url,
                        "record_count": r.record_count,
                        "has_status": r.has_status_field,
                    })

        print("\n" + "="*60)
        print("DISCOVERY SUMMARY")
        print("="*60)
        print(f"\nUsable endpoints found: {len(usable_endpoints)}")
        for ep in usable_endpoints:
            print(f"  • {ep['cpo_name']}: {ep['url']}")
            print(f"    Records: {ep['record_count']}, Has status: {ep['has_status']}")

        return {
            "timestamp": datetime.utcnow().isoformat(),
            "total_cpos_tested": len(SUSPECTED_ENDPOINTS),
            "usable_endpoints": usable_endpoints,
            "detailed_results": all_results,
        }

    def close(self):
        """Close the HTTP client."""
        self.client.close()


def run_discovery():
    """Run endpoint discovery and save results."""
    tester = EndpointTester()
    try:
        results = tester.run_full_discovery()

        # Save results
        output_file = "discovery_results.json"
        with open(output_file, "w") as f:
            json.dump(results, f, indent=2)
        print(f"\nResults saved to: {output_file}")

        return results
    finally:
        tester.close()


if __name__ == "__main__":
    run_discovery()
