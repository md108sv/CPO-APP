# UK EV Charger Analytics Platform

A production-grade system for collecting, normalising, and analysing utilisation data for UK public ultra-rapid EV chargers (≥100kW).

## Quick Deploy to Vercel

Deploy the dashboard instantly with demo data:

[![Deploy with Vercel](https://vercel.com/button)](https://vercel.com/new/clone?repository-url=https://github.com/YOUR_USERNAME/CPO-APP)

Or manually:

```bash
# Install Vercel CLI
npm i -g vercel

# Deploy (from project root)
vercel

# Deploy to production
vercel --prod
```

The demo mode shows realistic sample data for UK CPO networks. To connect real data, set `DEMO_MODE=false` and configure `DATABASE_URL` in Vercel environment variables.

## Overview

This platform enables commercial-grade analysis of UK Charge Point Operator (CPO) networks by:

- **Collecting** real-time charger status from multiple CPO APIs
- **Normalising** heterogeneous data into a unified schema
- **Calculating** utilisation, availability, and reliability metrics
- **Visualising** insights via an interactive dashboard

### Key Features

- Modular connector architecture for easy CPO integration
- TimescaleDB time-series storage with automatic compression
- Robust edge case handling (gaps, flapping, offline chargers)
- Production-ready with rate limiting, caching, and monitoring

## Architecture

```
┌─────────────────────────────────────────────────────────────────────┐
│                         CPO Analytics Platform                       │
├─────────────────────────────────────────────────────────────────────┤
│                                                                      │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐               │
│  │   Gridserve  │  │    Ionity    │  │   BP Pulse   │  ...          │
│  │  Connector   │  │  Connector   │  │  Connector   │               │
│  └──────┬───────┘  └──────┬───────┘  └──────┬───────┘               │
│         │                 │                 │                        │
│         └────────────────┬┴─────────────────┘                        │
│                          │                                           │
│                   ┌──────▼──────┐                                    │
│                   │  Ingestion  │  Rate limiting, caching,           │
│                   │   Service   │  retry logic, raw storage          │
│                   └──────┬──────┘                                    │
│                          │                                           │
│         ┌────────────────┼────────────────┐                         │
│         │                │                │                          │
│  ┌──────▼──────┐  ┌──────▼──────┐  ┌──────▼──────┐                  │
│  │    Sites    │  │   Status    │  │    Raw      │                  │
│  │   EVSEs     │  │   Events    │  │  Responses  │                  │
│  │ Connectors  │  │ (Hypertable)│  │ (Hypertable)│                  │
│  └─────────────┘  └──────┬──────┘  └─────────────┘                  │
│                          │                                           │
│                   ┌──────▼──────┐                                    │
│                   │ Aggregation │  Hourly → Daily → CPO metrics     │
│                   │   Service   │                                    │
│                   └──────┬──────┘                                    │
│                          │                                           │
│                   ┌──────▼──────┐                                    │
│                   │  Dashboard  │  Streamlit + Plotly                │
│                   │   (Web UI)  │                                    │
│                   └─────────────┘                                    │
│                                                                      │
└─────────────────────────────────────────────────────────────────────┘
```

## Data Sources

### Primary Sources

| CPO | Data Access Method | Notes |
|-----|-------------------|-------|
| **Gridserve** | Public API / Map JSON | Electric Highway network |
| **Ionity** | Public API | Pan-European HPC network |
| **BP Pulse** | Public API | Formerly Chargemaster/Polar |
| **Instavolt** | Public API | Retail-focused DC network |
| **Tesla** | Public API | Open-to-all Superchargers |
| **National Chargepoint Registry** | Open Data | Official UK government dataset |

### OCPI Support

The platform includes a generic OCPI (Open Charge Point Interface) connector for CPOs that expose standard OCPI endpoints. This enables integration with:
- Shell Recharge
- Fastned
- MFG EV Power
- Other OCPI-compliant networks

### Legal & Ethical Considerations

⚠️ **Important**: This platform is designed for legitimate data analysis.

1. **Respect robots.txt**: All connectors check and honour robots.txt directives
2. **Rate limiting**: Built-in rate limiting (default 30 req/min) prevents API abuse
3. **Caching**: 5-minute response caching reduces duplicate requests
4. **User-Agent**: Identifies requests with contact information
5. **ToS compliance**: Review each CPO's Terms of Service before deployment

The National Chargepoint Registry (NCR) data is explicitly open and free to use.

## Data Model

### Core Entities

```
CPO (1) ──┬── (N) Site (1) ──┬── (N) EVSE (1) ──┬── (N) Connector
          │                  │                  │
          │                  │                  └── StatusEvent (time-series)
          │                  │
          │                  └── DailyUtilisation (aggregated)
          │
          └── CPOMetrics (aggregated)
```

### Key Tables

| Table | Type | Description |
|-------|------|-------------|
| `status_events` | Hypertable | Time-series connector status |
| `hourly_utilisation` | Hypertable | Pre-aggregated hourly metrics |
| `daily_utilisation` | Regular | Daily site-level rollups |
| `raw_responses` | Hypertable | Audit trail (30-day retention) |

## Utilisation Metrics

### Definitions

| Metric | Formula | Description |
|--------|---------|-------------|
| **Utilisation Rate** | `occupied / (available + occupied)` | How often chargers are used when usable |
| **Availability Rate** | `(available + occupied) / total` | Uptime - how often chargers are usable |
| **Reliability Rate** | `1 - (fault + offline) / total` | How often chargers are operational |

### Edge Case Handling

- **Missing data**: Gaps >30 minutes are marked as interpolated
- **Status flapping**: Changes <30 seconds are filtered out
- **Offline chargers**: Tracked separately from faulted chargers
- **Data quality**: Completeness metric based on expected sample rate

## Quick Start

### Prerequisites

- Python 3.11+
- PostgreSQL 14+ with TimescaleDB extension
- Redis (optional, for task queues)

### Installation

```bash
# Clone repository
git clone <repository-url>
cd cpo-analytics

# Create virtual environment
python -m venv venv
source venv/bin/activate  # Linux/Mac
# or: venv\Scripts\activate  # Windows

# Install dependencies
pip install -e ".[dev]"

# Configure environment
cp .env.example .env
# Edit .env with your database credentials
```

### Database Setup

```bash
# Create database
createdb cpo_analytics

# Enable TimescaleDB (requires superuser)
psql -d cpo_analytics -c "CREATE EXTENSION IF NOT EXISTS timescaledb"

# Run migrations
python -m src.cli db-upgrade
```

### Running

```bash
# List available connectors
python -m src.cli list-connectors

# Run single ingestion
python -m src.cli ingest --cpo gridserve

# Run all connectors
python -m src.cli ingest

# Run continuous polling (5-minute intervals)
python -m src.cli ingest --continuous --interval 300

# Run aggregation
python -m src.cli aggregate --hours 24

# Launch dashboard
python -m src.cli dashboard
```

### Docker Deployment

```bash
docker-compose up -d
```

## Configuration

### Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `DB_HOST` | localhost | PostgreSQL host |
| `DB_PORT` | 5432 | PostgreSQL port |
| `DB_USER` | cpo_user | Database user |
| `DB_PASSWORD` | cpo_password | Database password |
| `DB_NAME` | cpo_analytics | Database name |
| `REDIS_URL` | redis://localhost:6379 | Redis connection URL |
| `INGEST_REQUESTS_PER_MINUTE` | 30 | Rate limit |
| `INGEST_POLL_INTERVAL` | 300 | Default poll interval (seconds) |

### Adding a New CPO

1. Create connector class in `src/connectors/`:

```python
from src.connectors.base import BaseConnector, ConnectorRegistry
from src.connectors.schemas import FetchResult, SiteData

@ConnectorRegistry.register("new-cpo")
class NewCPOConnector(BaseConnector):
    cpo_slug = "new-cpo"
    cpo_name = "New CPO Name"
    base_url = "https://api.newcpo.com"

    async def fetch_sites(self) -> FetchResult:
        # Implementation
        ...

    async def fetch_status(self) -> FetchResult:
        # Implementation
        ...
```

2. Import in `src/connectors/__init__.py`
3. Add CPO record to database or let auto-creation handle it

## Example Queries

### Current Network Status

```sql
SELECT
    c.name as cpo_name,
    con.current_status,
    COUNT(*) as count
FROM connectors con
JOIN evses e ON e.id = con.evse_id
JOIN sites s ON s.id = e.site_id
JOIN cpos c ON c.id = s.cpo_id
WHERE con.max_power_kw >= 100
GROUP BY c.name, con.current_status
ORDER BY c.name, count DESC;
```

### Average Utilisation by CPO (Last 7 Days)

```sql
SELECT
    c.name as cpo_name,
    AVG(hu.utilisation_rate) as avg_utilisation,
    AVG(hu.availability_rate) as avg_availability,
    SUM(hu.session_count) as total_sessions
FROM hourly_utilisation hu
JOIN connectors con ON con.id = hu.connector_id
JOIN evses e ON e.id = con.evse_id
JOIN sites s ON s.id = e.site_id
JOIN cpos c ON c.id = s.cpo_id
WHERE hu.hour >= NOW() - INTERVAL '7 days'
GROUP BY c.name
ORDER BY avg_utilisation DESC;
```

### Peak Hours Analysis

```sql
SELECT
    EXTRACT(HOUR FROM hu.hour) as hour_of_day,
    AVG(hu.utilisation_rate) as avg_utilisation
FROM hourly_utilisation hu
WHERE hu.hour >= NOW() - INTERVAL '30 days'
GROUP BY hour_of_day
ORDER BY avg_utilisation DESC
LIMIT 5;
```

### Site Reliability Report

```sql
SELECT
    s.name as site_name,
    c.name as cpo_name,
    COUNT(DISTINCT con.id) as connectors,
    AVG(hu.reliability_rate) as avg_reliability,
    SUM(hu.time_out_of_service) / 3600.0 as fault_hours
FROM hourly_utilisation hu
JOIN connectors con ON con.id = hu.connector_id
JOIN evses e ON e.id = con.evse_id
JOIN sites s ON s.id = e.site_id
JOIN cpos c ON c.id = s.cpo_id
WHERE hu.hour >= NOW() - INTERVAL '7 days'
GROUP BY s.id, s.name, c.name
HAVING AVG(hu.reliability_rate) < 0.95
ORDER BY avg_reliability ASC;
```

## Development

### Running Tests

```bash
pytest tests/
pytest tests/ -v --cov=src
```

### Code Quality

```bash
# Format code
black src/ tests/
ruff check src/ tests/

# Type checking
mypy src/
```

### Project Structure

```
cpo-analytics/
├── src/
│   ├── connectors/          # CPO-specific data fetchers
│   │   ├── base.py         # Abstract base class
│   │   ├── schemas.py      # Pydantic data models
│   │   ├── gridserve.py    # Gridserve connector
│   │   ├── ionity.py       # Ionity connector
│   │   └── ...
│   ├── models/             # SQLAlchemy models
│   │   ├── charger.py      # Core domain models
│   │   └── analytics.py    # Aggregation models
│   ├── processing/         # Data processing
│   │   ├── ingestion.py    # Data ingestion service
│   │   ├── aggregator.py   # Metric aggregation
│   │   └── utilisation.py  # Utilisation calculation
│   ├── dashboard/          # Streamlit dashboard
│   │   └── app.py
│   └── cli.py              # Command-line interface
├── migrations/             # Alembic migrations
├── config/                 # Configuration
├── tests/                  # Test suite
└── docs/                   # Additional documentation
```

## Scalability Considerations

### Current Design (MVP)

- Single-process polling with async I/O
- TimescaleDB automatic partitioning
- 7-day compression policy

### Production Scaling

1. **Horizontal polling**: Use Celery/Redis for distributed task execution
2. **Read replicas**: Scale dashboard queries across replicas
3. **Caching layer**: Add Redis caching for dashboard queries
4. **Kubernetes**: Deploy with HPA based on queue depth

## Limitations & Assumptions

### Assumptions

1. **5-minute polling** captures sufficient granularity for utilisation analysis
2. **Status persistence**: Charger status remains constant between polls
3. **Power ratings** are maximum values (actual delivery may vary)
4. **Open-to-all** Tesla sites are identified correctly

### Limitations

1. **No real-time streaming**: Uses polling, not webhooks/streaming
2. **Historical data**: Only available from start of collection
3. **Energy data**: Not available from most CPO APIs
4. **Session duration**: Estimated from status transitions, not actual sessions

## Roadmap

- [ ] Add Osprey, Shell Recharge, Fastned connectors
- [ ] Implement predictive availability model
- [ ] Add geographic analysis (e.g., utilisation by region)
- [ ] Energy delivery estimation from charging curves
- [ ] Alert system for reliability issues

## License

MIT License - see LICENSE file for details.

## Contributing

Contributions welcome! Please read CONTRIBUTING.md for guidelines.

## Support

For issues and feature requests, please use the GitHub issue tracker.
