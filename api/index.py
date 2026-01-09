"""
FastAPI backend for Vercel serverless deployment.

Provides API endpoints for the CPO Analytics dashboard.
Supports both real database and demo mode.
"""

import os
import random
from datetime import datetime, timedelta
from typing import Optional

from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

# Check if we're in demo mode (no database)
DEMO_MODE = os.environ.get("DEMO_MODE", "true").lower() == "true"
DATABASE_URL = os.environ.get("DATABASE_URL")

app = FastAPI(
    title="CPO Analytics API",
    description="UK EV Charger Utilisation Analytics",
    version="1.0.0",
)

# Enable CORS for frontend
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Response models
class CPOSummary(BaseModel):
    cpo_name: str
    slug: str
    site_count: int
    connector_count: int
    ultra_rapid_count: int
    total_power_kw: float
    current_availability: float


class UtilisationPoint(BaseModel):
    timestamp: str
    cpo_name: str
    utilisation_rate: float
    availability_rate: float
    reliability_rate: float
    session_count: int


class SiteData(BaseModel):
    site_name: str
    cpo_name: str
    postcode: Optional[str]
    latitude: float
    longitude: float
    connector_count: int
    avg_utilisation: float
    site_type: Optional[str]


class HourlyProfile(BaseModel):
    hour: int
    day: int
    avg_utilisation: float


class StatusDistribution(BaseModel):
    cpo_name: str
    status: str
    count: int


# Demo data generators
def generate_demo_cpos() -> list[CPOSummary]:
    """Generate realistic demo CPO data."""
    cpos = [
        ("Gridserve Electric Highway", "gridserve", 95, 380, 95000),
        ("Ionity", "ionity", 52, 312, 109200),
        ("BP Pulse", "bp-pulse", 180, 420, 84000),
        ("Instavolt", "instavolt", 450, 900, 90000),
        ("Tesla Supercharger", "tesla", 85, 680, 170000),
        ("Shell Recharge", "shell-recharge", 45, 180, 54000),
        ("Osprey", "osprey", 120, 240, 36000),
        ("Fastned", "fastned", 25, 100, 30000),
        ("MFG EV Power", "mfg", 60, 180, 45000),
        ("GeniePoint", "geniepoint", 80, 160, 24000),
    ]

    return [
        CPOSummary(
            cpo_name=name,
            slug=slug,
            site_count=sites,
            connector_count=connectors,
            ultra_rapid_count=connectors,
            total_power_kw=power,
            current_availability=random.uniform(0.75, 0.95),
        )
        for name, slug, sites, connectors, power in cpos
    ]


def generate_demo_timeseries(days: int, cpo_slug: Optional[str]) -> list[UtilisationPoint]:
    """Generate demo utilisation time series."""
    cpos = ["Gridserve", "Ionity", "BP Pulse", "Instavolt", "Tesla"]
    if cpo_slug:
        cpo_map = {
            "gridserve": "Gridserve",
            "ionity": "Ionity",
            "bp-pulse": "BP Pulse",
            "instavolt": "Instavolt",
            "tesla": "Tesla",
        }
        cpos = [cpo_map.get(cpo_slug, "Gridserve")]

    data = []
    now = datetime.utcnow()

    for cpo in cpos:
        # Base utilisation varies by CPO
        base_util = {"Gridserve": 0.45, "Ionity": 0.52, "BP Pulse": 0.38,
                     "Instavolt": 0.42, "Tesla": 0.58}.get(cpo, 0.4)

        for hour_offset in range(days * 24):
            ts = now - timedelta(hours=hour_offset)
            hour = ts.hour
            day = ts.weekday()

            # Time-of-day pattern (higher during day)
            hour_factor = 0.3 + 0.7 * max(0, 1 - abs(hour - 14) / 10)

            # Weekend slightly lower
            weekend_factor = 0.85 if day >= 5 else 1.0

            # Add noise
            noise = random.uniform(-0.1, 0.1)

            util = min(1.0, max(0.0, base_util * hour_factor * weekend_factor + noise))
            avail = random.uniform(0.92, 0.99)
            reliab = random.uniform(0.94, 0.99)
            sessions = int(random.uniform(2, 15) * hour_factor)

            data.append(UtilisationPoint(
                timestamp=ts.isoformat(),
                cpo_name=cpo,
                utilisation_rate=round(util, 3),
                availability_rate=round(avail, 3),
                reliability_rate=round(reliab, 3),
                session_count=sessions,
            ))

    return sorted(data, key=lambda x: x.timestamp)


def generate_demo_sites(cpo_slug: Optional[str]) -> list[SiteData]:
    """Generate demo site data with realistic UK locations."""
    sites_data = [
        # Motorway services
        ("Rugby Services", "Gridserve", "CV23 0XN", 52.3717, -1.2553, 8, "motorway_services"),
        ("Cobham Services", "Gridserve", "KT11 3DB", 51.3167, -0.4167, 12, "motorway_services"),
        ("Wetherby Services", "Ionity", "LS22 5GT", 53.9167, -1.3833, 6, "motorway_services"),
        ("Beaconsfield Services", "Ionity", "HP9 2SE", 51.6000, -0.6333, 6, "motorway_services"),
        ("South Mimms", "BP Pulse", "EN6 3QQ", 51.6833, -0.2167, 10, "motorway_services"),

        # Retail
        ("Tesco Purley", "Instavolt", "CR8 2AA", 51.3375, -0.1133, 4, "retail"),
        ("Lidl Manchester", "Instavolt", "M4 5BD", 53.4850, -2.2333, 2, "retail"),
        ("Costa Birmingham", "BP Pulse", "B1 1TT", 52.4814, -1.8983, 2, "retail"),
        ("McDonalds Leeds", "Instavolt", "LS1 4AP", 53.7950, -1.5450, 2, "retail"),

        # Tesla Superchargers
        ("Tesla London Park Royal", "Tesla", "NW10 7XF", 51.5333, -0.2667, 20, "supercharger"),
        ("Tesla Reading", "Tesla", "RG2 0TG", 51.4333, -0.9667, 12, "supercharger"),
        ("Tesla Bristol", "Tesla", "BS1 3XD", 51.4500, -2.5833, 16, "supercharger"),
        ("Tesla Edinburgh", "Tesla", "EH11 4DG", 55.9333, -3.2333, 12, "supercharger"),
        ("Tesla Manchester Trafford", "Tesla", "M17 8AA", 53.4667, -2.3167, 24, "supercharger"),

        # More varied locations
        ("Shell Fulham", "Shell Recharge", "SW6 2TY", 51.4750, -0.2083, 6, "forecourt"),
        ("Osprey Croydon", "Osprey", "CR0 4RZ", 51.3833, -0.1000, 4, "retail"),
        ("Fastned Sunderland", "Fastned", "SR5 3XG", 54.9167, -1.3833, 4, "motorway_services"),
        ("MFG Grantham", "MFG EV Power", "NG31 7UH", 52.9167, -0.6333, 6, "forecourt"),
        ("GeniePoint Norwich", "GeniePoint", "NR1 3NG", 52.6333, 1.3000, 2, "car_park"),

        # Scotland
        ("Ionity Glasgow", "Ionity", "G1 1DU", 55.8600, -4.2500, 6, "motorway_services"),
        ("Gridserve Aberdeen", "Gridserve", "AB11 5QH", 57.1500, -2.1000, 8, "motorway_services"),

        # Wales
        ("BP Pulse Cardiff", "BP Pulse", "CF10 1EP", 51.4800, -3.1800, 8, "destination"),
        ("Instavolt Swansea", "Instavolt", "SA1 8QB", 51.6200, -3.9400, 4, "retail"),

        # More England
        ("Tesla Cambridge", "Tesla", "CB1 2GA", 52.2000, 0.1200, 8, "supercharger"),
        ("Ionity Exeter", "Ionity", "EX1 1UG", 50.7250, -3.5333, 6, "motorway_services"),
        ("Gridserve Milton Keynes", "Gridserve", "MK9 3PD", 52.0400, -0.7600, 12, "retail"),
        ("BP Pulse Newcastle", "BP Pulse", "NE1 4ST", 54.9750, -1.6100, 6, "destination"),
        ("Osprey Liverpool", "Osprey", "L1 9BG", 53.4000, -2.9800, 4, "retail"),
        ("Instavolt Sheffield", "Instavolt", "S1 2GE", 53.3800, -1.4700, 4, "retail"),
    ]

    # Filter by CPO if specified
    if cpo_slug:
        cpo_map = {
            "gridserve": "Gridserve",
            "ionity": "Ionity",
            "bp-pulse": "BP Pulse",
            "instavolt": "Instavolt",
            "tesla": "Tesla",
            "shell-recharge": "Shell Recharge",
            "osprey": "Osprey",
            "fastned": "Fastned",
            "mfg": "MFG EV Power",
            "geniepoint": "GeniePoint",
        }
        filter_cpo = cpo_map.get(cpo_slug)
        if filter_cpo:
            sites_data = [s for s in sites_data if s[1] == filter_cpo]

    return [
        SiteData(
            site_name=name,
            cpo_name=cpo,
            postcode=postcode,
            latitude=lat,
            longitude=lon,
            connector_count=connectors,
            avg_utilisation=round(random.uniform(0.25, 0.75), 3),
            site_type=site_type,
        )
        for name, cpo, postcode, lat, lon, connectors, site_type in sites_data
    ]


def generate_demo_hourly_profile(cpo_slug: Optional[str]) -> list[HourlyProfile]:
    """Generate demo hourly utilisation profile."""
    data = []

    for day in range(7):
        for hour in range(24):
            # Base pattern: low at night, peak midday/afternoon
            if 0 <= hour < 6:
                base = 0.15
            elif 6 <= hour < 9:
                base = 0.35 + (hour - 6) * 0.1
            elif 9 <= hour < 17:
                base = 0.55 + 0.15 * (1 - abs(hour - 13) / 4)
            elif 17 <= hour < 21:
                base = 0.50 - (hour - 17) * 0.05
            else:
                base = 0.25 - (hour - 21) * 0.03

            # Weekend adjustment
            if day in [5, 6]:
                base *= 0.85

            # Add some variation
            util = base + random.uniform(-0.05, 0.05)

            data.append(HourlyProfile(
                hour=hour,
                day=day,
                avg_utilisation=round(max(0, min(1, util)), 3),
            ))

    return data


def generate_demo_status() -> list[StatusDistribution]:
    """Generate demo status distribution."""
    cpos = ["Gridserve", "Ionity", "BP Pulse", "Instavolt", "Tesla"]
    statuses = ["available", "occupied", "charging", "out_of_service", "offline"]

    data = []
    for cpo in cpos:
        total = random.randint(100, 400)
        available = int(total * random.uniform(0.5, 0.7))
        occupied = int(total * random.uniform(0.15, 0.3))
        charging = int(total * random.uniform(0.05, 0.15))
        oos = int(total * random.uniform(0.02, 0.08))
        offline = total - available - occupied - charging - oos

        for status, count in [
            ("available", available),
            ("occupied", occupied),
            ("charging", charging),
            ("out_of_service", oos),
            ("offline", max(0, offline)),
        ]:
            if count > 0:
                data.append(StatusDistribution(
                    cpo_name=cpo,
                    status=status,
                    count=count,
                ))

    return data


# Database functions (for when not in demo mode)
def get_db_connection():
    """Get database connection."""
    if not DATABASE_URL:
        return None

    try:
        from sqlalchemy import create_engine
        return create_engine(DATABASE_URL)
    except Exception:
        return None


# API Routes
@app.get("/")
async def root():
    """API root - health check."""
    return {
        "status": "ok",
        "service": "CPO Analytics API",
        "version": "1.0.0",
        "demo_mode": DEMO_MODE,
    }


@app.get("/api/cpos", response_model=list[CPOSummary])
async def get_cpos():
    """Get CPO summary statistics."""
    if DEMO_MODE:
        return generate_demo_cpos()

    # Real database query
    engine = get_db_connection()
    if not engine:
        return generate_demo_cpos()

    import pandas as pd
    query = """
        SELECT
            c.name as cpo_name,
            c.slug,
            COUNT(DISTINCT s.id) as site_count,
            COUNT(DISTINCT con.id) as connector_count,
            COUNT(DISTINCT con.id) FILTER (WHERE con.max_power_kw >= 100) as ultra_rapid_count,
            COALESCE(SUM(con.max_power_kw), 0) as total_power_kw,
            AVG(CASE WHEN con.current_status = 'available' THEN 1.0 ELSE 0.0 END) as current_availability
        FROM cpos c
        LEFT JOIN sites s ON s.cpo_id = c.id
        LEFT JOIN evses e ON e.site_id = s.id
        LEFT JOIN connectors con ON con.evse_id = e.id
        WHERE c.is_active = true
        GROUP BY c.id, c.name, c.slug
        ORDER BY connector_count DESC
    """
    df = pd.read_sql(query, engine)
    return [CPOSummary(**row) for row in df.to_dict("records")]


@app.get("/api/utilisation", response_model=list[UtilisationPoint])
async def get_utilisation(
    days: int = Query(default=7, ge=1, le=90),
    cpo: Optional[str] = Query(default=None),
):
    """Get utilisation time series."""
    if DEMO_MODE:
        return generate_demo_timeseries(days, cpo)

    engine = get_db_connection()
    if not engine:
        return generate_demo_timeseries(days, cpo)

    import pandas as pd
    cpo_filter = f"AND c.slug = '{cpo}'" if cpo else ""
    query = f"""
        SELECT
            hu.hour as timestamp,
            c.name as cpo_name,
            AVG(hu.utilisation_rate) as utilisation_rate,
            AVG(hu.availability_rate) as availability_rate,
            AVG(hu.reliability_rate) as reliability_rate,
            SUM(hu.session_count) as session_count
        FROM hourly_utilisation hu
        JOIN connectors con ON con.id = hu.connector_id
        JOIN evses e ON e.id = con.evse_id
        JOIN sites s ON s.id = e.site_id
        JOIN cpos c ON c.id = s.cpo_id
        WHERE hu.hour >= NOW() - INTERVAL '{days} days'
        {cpo_filter}
        GROUP BY hu.hour, c.name
        ORDER BY hu.hour
    """
    df = pd.read_sql(query, engine)
    df["timestamp"] = df["timestamp"].astype(str)
    return [UtilisationPoint(**row) for row in df.to_dict("records")]


@app.get("/api/sites", response_model=list[SiteData])
async def get_sites(cpo: Optional[str] = Query(default=None)):
    """Get site data with utilisation metrics."""
    if DEMO_MODE:
        return generate_demo_sites(cpo)

    engine = get_db_connection()
    if not engine:
        return generate_demo_sites(cpo)

    import pandas as pd
    cpo_filter = f"AND c.slug = '{cpo}'" if cpo else ""
    query = f"""
        SELECT
            s.name as site_name,
            c.name as cpo_name,
            s.postcode,
            s.latitude,
            s.longitude,
            COUNT(DISTINCT con.id) as connector_count,
            COALESCE(AVG(du.avg_utilisation_rate), 0) as avg_utilisation,
            s.site_type
        FROM sites s
        JOIN cpos c ON c.id = s.cpo_id
        LEFT JOIN evses e ON e.site_id = s.id
        LEFT JOIN connectors con ON con.evse_id = e.id
        LEFT JOIN daily_utilisation du ON du.site_id = s.id
            AND du.date >= CURRENT_DATE - INTERVAL '7 days'
        WHERE 1=1 {cpo_filter}
        GROUP BY s.id, s.name, s.postcode, s.latitude, s.longitude, s.site_type, c.name
        HAVING COUNT(DISTINCT con.id) > 0
        ORDER BY avg_utilisation DESC
    """
    df = pd.read_sql(query, engine)
    return [SiteData(**row) for row in df.to_dict("records")]


@app.get("/api/hourly-profile", response_model=list[HourlyProfile])
async def get_hourly_profile(cpo: Optional[str] = Query(default=None)):
    """Get average utilisation by hour of day and day of week."""
    if DEMO_MODE:
        return generate_demo_hourly_profile(cpo)

    engine = get_db_connection()
    if not engine:
        return generate_demo_hourly_profile(cpo)

    import pandas as pd
    cpo_filter = f"AND c.slug = '{cpo}'" if cpo else ""
    query = f"""
        SELECT
            EXTRACT(HOUR FROM hu.hour)::int as hour,
            EXTRACT(DOW FROM hu.hour)::int as day,
            AVG(hu.utilisation_rate) as avg_utilisation
        FROM hourly_utilisation hu
        JOIN connectors con ON con.id = hu.connector_id
        JOIN evses e ON e.id = con.evse_id
        JOIN sites s ON s.id = e.site_id
        JOIN cpos c ON c.id = s.cpo_id
        WHERE hu.hour >= NOW() - INTERVAL '30 days'
        {cpo_filter}
        GROUP BY hour, day
        ORDER BY day, hour
    """
    df = pd.read_sql(query, engine)
    return [HourlyProfile(**row) for row in df.to_dict("records")]


@app.get("/api/status", response_model=list[StatusDistribution])
async def get_status_distribution():
    """Get current status distribution by CPO."""
    if DEMO_MODE:
        return generate_demo_status()

    engine = get_db_connection()
    if not engine:
        return generate_demo_status()

    import pandas as pd
    query = """
        SELECT
            c.name as cpo_name,
            con.current_status as status,
            COUNT(*) as count
        FROM connectors con
        JOIN evses e ON e.id = con.evse_id
        JOIN sites s ON s.id = e.site_id
        JOIN cpos c ON c.id = s.cpo_id
        WHERE con.max_power_kw >= 100
        GROUP BY c.name, con.current_status
        ORDER BY c.name, count DESC
    """
    df = pd.read_sql(query, engine)
    return [StatusDistribution(**row) for row in df.to_dict("records")]


# For local development
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
