#!/usr/bin/env python3
"""
Endpoint Discovery Script

Run this script to:
1. Test known public endpoints (Open Charge Map, UK NCR)
2. Test suspected CPO endpoints
3. Generate a configuration file for the collector

Usage:
    python scripts/discover_endpoints.py
    python scripts/discover_endpoints.py --test-url "https://example.com/api/chargers"
    python scripts/discover_endpoints.py --stability-test "https://example.com/api/status"
"""

import argparse
import json
import sys
from pathlib import Path

# Add src to path
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from discovery.tester import EndpointTester, run_discovery
from discovery.endpoints import get_verified_endpoints, KNOWN_ENDPOINTS


def test_verified_endpoints():
    """Test all verified endpoints."""
    print("\n" + "="*60)
    print("TESTING VERIFIED ENDPOINTS")
    print("="*60)

    tester = EndpointTester()
    results = []

    for endpoint in get_verified_endpoints():
        print(f"\nTesting: {endpoint.cpo_name}")
        print(f"URL: {endpoint.endpoint_url}")

        result = tester.test_endpoint(
            url=endpoint.endpoint_url,
            cpo_name=endpoint.cpo_name,
            params=endpoint.params,
            headers=endpoint.headers,
        )

        if result.success:
            print(f"  ✓ Success! {result.record_count} records")
            print(f"  Response time: {result.response_time_ms:.0f}ms")
            print(f"  Size: {result.response_size_bytes / 1024:.1f} KB")
        else:
            print(f"  ✗ Failed: {result.error_message}")

        results.append(result.to_dict())

    tester.close()
    return results


def test_single_url(url: str):
    """Test a single URL."""
    print(f"\nTesting URL: {url}")

    tester = EndpointTester()
    result = tester.test_endpoint(url, "Custom Test")

    print("\n" + "-"*40)
    print(f"Status Code: {result.status_code}")
    print(f"Success: {result.success}")
    print(f"Response Time: {result.response_time_ms:.0f}ms" if result.response_time_ms else "N/A")
    print(f"Is JSON: {result.is_json}")
    print(f"Record Count: {result.record_count}")
    print(f"Has Status Field: {result.has_status_field}")
    print(f"Has Location Field: {result.has_location_field}")
    print(f"Requires Auth: {result.requires_auth}")
    print(f"Rate Limited: {result.rate_limited}")
    print(f"USABLE: {result.usable}")

    if result.all_fields:
        print(f"\nAll Fields ({len(result.all_fields)}):")
        for field in sorted(result.all_fields)[:30]:
            print(f"  • {field}")
        if len(result.all_fields) > 30:
            print(f"  ... and {len(result.all_fields) - 30} more")

    if result.sample_record:
        print("\nSample Record:")
        print(json.dumps(result.sample_record, indent=2)[:2000])

    if result.error_message:
        print(f"\nError: {result.error_message}")

    tester.close()
    return result.to_dict()


def test_stability(url: str, calls: int = 3, interval: float = 60):
    """Test endpoint stability over multiple calls."""
    print(f"\nStability test: {url}")
    print(f"Making {calls} calls with {interval}s interval")

    tester = EndpointTester()
    result = tester.test_stability(url, calls=calls, interval_seconds=interval)

    print("\n" + "-"*40)
    print(f"Calls Made: {result['calls_made']}")
    print(f"Successful: {result['successful_calls']}")
    print(f"Schema Stable: {result['schema_stable']}")
    print(f"Data Changing: {result['data_changing']}")
    print(f"Avg Response Time: {result['avg_response_time_ms']:.0f}ms")

    tester.close()
    return result


def print_browser_instructions():
    """Print instructions for manual browser-based discovery."""
    print("""
================================================================================
MANUAL ENDPOINT DISCOVERY GUIDE
================================================================================

For CPOs where automated testing fails (403, authentication), you can discover
endpoints manually using browser DevTools.

STEP-BY-STEP PROCESS:
---------------------

1. OPEN THE CPO'S CHARGER MAP
   Example: https://www.gridserve.com/find-a-site/

2. OPEN BROWSER DEVTOOLS
   - Chrome/Edge: Press F12 or Ctrl+Shift+I
   - Firefox: Press F12 or Ctrl+Shift+I
   - Safari: Press Cmd+Option+I

3. GO TO NETWORK TAB
   - Filter by 'XHR' or 'Fetch' to see API calls
   - Enable 'Preserve log' to keep requests during navigation

4. REFRESH THE PAGE
   - Watch for requests loading location/charger data
   - Look for JSON responses with location arrays

5. INTERACT WITH THE MAP
   - Pan and zoom to trigger tile/bounds requests
   - Click on charger markers to load status details

6. IDENTIFY USEFUL ENDPOINTS
   Look for requests that return:
   - Arrays of locations/chargers
   - Status fields (available, occupied, etc.)
   - Coordinates (lat/lng)

7. TEST THE ENDPOINT
   - Right-click request → Copy → Copy as cURL
   - Paste in terminal to verify it works without auth
   - Remove any session cookies from the curl command

8. EXTRACT ENDPOINT DETAILS
   Note down:
   - URL pattern
   - Required query parameters
   - Response structure
   - Update frequency (compare responses over time)

EXAMPLE CURL COMMANDS TO TRY:
-----------------------------

# Open Charge Map (verified working)
curl "https://api.openchargemap.io/v3/poi/?output=json&countrycode=GB&maxresults=100&compact=true"

# UK National Chargepoint Registry (verified working)
curl "https://chargepoints.dft.gov.uk/api/retrieve/registry/format/json"

COMMON ENDPOINT PATTERNS:
-------------------------

REST APIs:
  /api/locations
  /api/v1/chargers
  /api/stations
  /chargepoints/list

GraphQL:
  /graphql with query containing "locations" or "chargers"

GeoJSON:
  /locations.geojson
  /api/map/features

WordPress:
  /wp-json/wp/v2/locations
  /wp-json/custom/v1/chargers

ADDING DISCOVERED ENDPOINTS:
----------------------------

Once you find a working endpoint, add it to:
  src/discovery/endpoints.py

Example configuration:
```python
CPOEndpoint(
    cpo_name="Example CPO",
    cpo_slug="example",
    endpoint_url="https://example.com/api/chargers",
    endpoint_type=EndpointType.COMBINED,
    data_format=DataFormat.JSON,
    poll_interval_seconds=300,
    locations_path="$.data",
    evse_id_field="id",
    status_field="status",
    lat_field="location.lat",
    lon_field="location.lng",
    verified=True,
    last_verified="2025-01-10",
)
```
================================================================================
""")


def main():
    parser = argparse.ArgumentParser(description="Discover CPO API endpoints")
    parser.add_argument("--test-url", "-u", help="Test a specific URL")
    parser.add_argument("--stability-test", "-s", help="Run stability test on URL")
    parser.add_argument("--calls", "-c", type=int, default=3, help="Number of calls for stability test")
    parser.add_argument("--interval", "-i", type=float, default=60, help="Interval between calls (seconds)")
    parser.add_argument("--verified-only", "-v", action="store_true", help="Only test verified endpoints")
    parser.add_argument("--full-discovery", "-f", action="store_true", help="Run full discovery on all suspected endpoints")
    parser.add_argument("--instructions", action="store_true", help="Print manual discovery instructions")

    args = parser.parse_args()

    if args.instructions:
        print_browser_instructions()
        return

    if args.test_url:
        test_single_url(args.test_url)
        return

    if args.stability_test:
        test_stability(args.stability_test, calls=args.calls, interval=args.interval)
        return

    if args.verified_only:
        test_verified_endpoints()
        return

    if args.full_discovery:
        run_discovery()
        return

    # Default: test verified endpoints
    print("Running default: testing verified endpoints")
    print("Use --help for more options")
    print("Use --instructions for manual discovery guide")
    test_verified_endpoints()


if __name__ == "__main__":
    main()
