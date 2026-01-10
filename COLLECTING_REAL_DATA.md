# Collecting Real EV Charger Data

This guide explains how to collect real charger availability data from public sources.

## Overview

Real charger data is obtained by:
1. Discovering public API endpoints used by CPO web maps
2. Polling these endpoints at regular intervals
3. Storing timestamped snapshots
4. Deriving utilisation metrics from status changes

**Important:** We only use publicly accessible, unauthenticated endpoints. No login, contracts, or special access required.

## Quick Start

### 1. Test Available Endpoints

```bash
# Test verified public endpoints
python scripts/discover_endpoints.py --verified-only

# Test a specific URL
python scripts/discover_endpoints.py --test-url "https://api.openchargemap.io/v3/poi/?countrycode=GB&maxresults=100"

# Print manual discovery instructions
python scripts/discover_endpoints.py --instructions
```

### 2. Start Data Collection

```bash
# Run collector with SQLite storage
python scripts/run_collector.py --sqlite

# Run once (single poll, good for testing)
python scripts/run_collector.py --once --sqlite

# Custom polling interval (seconds)
python scripts/run_collector.py --interval 120 --sqlite
```

### 3. View Collected Data

Once data is collected, the API will automatically use it:
- Start the API locally: `uvicorn api.index:app --reload`
- Or deploy to Vercel with the SQLite database

## Verified Public Data Sources

### Open Charge Map
- **URL:** `https://api.openchargemap.io/v3/poi/`
- **Status:** ✅ Verified working
- **Type:** Community database with some live status
- **Rate limit:** Be considerate (10+ min intervals recommended)
- **Data:** Location, connector types, power levels, some status

```bash
curl "https://api.openchargemap.io/v3/poi/?output=json&countrycode=GB&maxresults=100&minpowerkw=100"
```

### UK National Chargepoint Registry
- **URL:** `https://chargepoints.dft.gov.uk/api/retrieve/registry/format/json`
- **Status:** ✅ Verified working
- **Type:** Government open data
- **Rate limit:** Daily updates sufficient
- **Data:** Static registry, no live status

```bash
curl "https://chargepoints.dft.gov.uk/api/retrieve/registry/format/json"
```

## Discovering New Endpoints

Most CPOs expose their charger data through public web maps. Here's how to find the endpoints:

### Browser Method

1. **Open the CPO's charger map** in Chrome/Firefox
2. **Open DevTools** (F12) → Network tab
3. **Filter by XHR/Fetch** to see API calls
4. **Refresh the page** and watch for JSON requests
5. **Click on charger markers** to trigger status requests
6. **Right-click → Copy as cURL** to test the endpoint

### What to Look For

| Endpoint Pattern | Typical Content |
|------------------|-----------------|
| `/api/locations` | All charger locations |
| `/api/status` | Real-time status |
| `/graphql` | GraphQL queries |
| `*.geojson` | GeoJSON features |

### Testing an Endpoint

```bash
# Test if endpoint works without auth
python scripts/discover_endpoints.py --test-url "https://example.com/api/chargers"

# Test stability (3 calls, 60s apart)
python scripts/discover_endpoints.py --stability-test "https://example.com/api/status" --calls 3 --interval 60
```

### Adding a Discovered Endpoint

Edit `src/discovery/endpoints.py`:

```python
CPOEndpoint(
    cpo_name="Example CPO",
    cpo_slug="example",
    endpoint_url="https://example.com/api/chargers",
    endpoint_type=EndpointType.COMBINED,
    data_format=DataFormat.JSON,
    poll_interval_seconds=300,  # 5 minutes
    locations_path="$.data.locations",  # JSONPath to array
    evse_id_field="id",
    status_field="status",
    lat_field="coordinates.lat",
    lon_field="coordinates.lng",
    status_mapping={
        "AVAILABLE": "available",
        "CHARGING": "occupied",
        "OFFLINE": "out_of_service",
    },
    verified=True,
    last_verified="2025-01-10",
)
```

## Data Storage

### File Storage (Default)

Snapshots stored as JSON files:
```
data/snapshots/
  2025-01-10/
    openchargemap/
      2025-01-10T12-00-00.json
      2025-01-10T12-05-00.json
```

### SQLite Storage (Recommended)

For better query performance:

```bash
python scripts/run_collector.py --sqlite --db-path data/charger_status.db
```

Database schema:
- `status_snapshots` - Raw status records with timestamps
- `charging_sessions` - Derived session data
- `hourly_stats` - Aggregated hourly metrics

### TimescaleDB (Production)

For large-scale deployment, use TimescaleDB. Schema in:
`src/collector/storage.py` → `TIMESCALEDB_SCHEMA`

## Deriving Metrics

### Sessions from Status Changes

A charging session is detected when:
- Status changes TO 'occupied' → Session start
- Status changes FROM 'occupied' → Session end

Accuracy depends on polling interval:
- 5-minute polling → ±5 minute accuracy
- Sessions shorter than polling interval may be missed

### Utilisation Rate

```
utilisation = time_in_occupied / time_in_(available + occupied)
```

### Availability Rate

```
availability = time_in_(available + occupied) / total_time
```

## Limitations

### What You CAN Get
- ✅ Charger locations and metadata
- ✅ Current status (available/occupied/offline)
- ✅ Connector types and power ratings
- ✅ Historical status (by polling over time)
- ✅ Derived session counts and durations

### What You CANNOT Get
- ❌ Energy dispensed (kWh)
- ❌ Actual charging power
- ❌ Pricing per session
- ❌ User information
- ❌ Queue length
- ❌ Reservation status
- ❌ Internal fault codes

## Ethical Guidelines

1. **Only access public endpoints** - No login bypassing
2. **Respect rate limits** - Wait if you get 429 responses
3. **Use reasonable intervals** - 5+ minutes between polls
4. **Identify yourself** - Use descriptive User-Agent
5. **Don't overload servers** - Implement backoff on errors
6. **Stop if asked** - Honor legal requests

## Troubleshooting

### Endpoint returns 403

The endpoint requires authentication or is blocking automated access.
- Try with browser User-Agent
- Check if there's a public version
- Some endpoints only work from specific referrers

### Data quality issues

- **Status always 'unknown'**: Endpoint may not include live status
- **No location data**: Check the field mapping configuration
- **Duplicate records**: Verify evse_id field is correct

### Collection stops working

- Endpoint may have changed URL or schema
- Rate limiting may have kicked in
- Run `--test-url` to diagnose

## Example: Full Collection Pipeline

```bash
# 1. Discover what's available
python scripts/discover_endpoints.py --full-discovery

# 2. Start collecting (runs continuously)
python scripts/run_collector.py --sqlite --verbose

# 3. In another terminal, start the API
cd /home/user/CPO-APP
uvicorn api.index:app --reload --port 8000

# 4. View in browser
open http://localhost:8000/
```

The dashboard will automatically show real data once collection has gathered enough snapshots.
