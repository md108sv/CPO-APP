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
SUPABASE_DB_URL = os.environ.get("SUPABASE_DB_URL")
SQLITE_DB_PATH = os.environ.get("SQLITE_DB_PATH", "data/charger_status.db")


def get_supabase_connection():
    """Get Supabase PostgreSQL connection if available."""
    if not SUPABASE_DB_URL:
        return None

    try:
        import pg8000
        import urllib.parse
        # Parse connection string: postgresql://user:pass@host:port/dbname
        parsed = urllib.parse.urlparse(SUPABASE_DB_URL)
        conn = pg8000.connect(
            user=parsed.username,
            password=urllib.parse.unquote(parsed.password) if parsed.password else None,
            host=parsed.hostname,
            port=parsed.port or 5432,
            database=parsed.path.lstrip('/'),
        )
        return conn
    except Exception:
        return None


def query_supabase_live_status():
    """Query live status from Supabase."""
    conn = get_supabase_connection()
    if not conn:
        return None

    try:
        cursor = conn.cursor()
        cursor.execute("""
            WITH latest_status AS (
                SELECT DISTINCT ON (cpo_name, evse_id)
                    cpo_name,
                    cpo_slug,
                    evse_id,
                    status,
                    captured_at
                FROM status_snapshots
                WHERE captured_at >= NOW() - INTERVAL '2 hours'
                ORDER BY cpo_name, evse_id, captured_at DESC
            )
            SELECT
                cpo_name,
                COALESCE(cpo_slug, 'unknown') as cpo_slug,
                COUNT(*) as total_connectors,
                COUNT(*) FILTER (WHERE status = 'available') as available,
                COUNT(*) FILTER (WHERE status = 'occupied') as in_use,
                COUNT(*) FILTER (WHERE status = 'out_of_service') as out_of_service,
                COUNT(*) FILTER (WHERE status IN ('unknown', 'offline')) as offline,
                MAX(captured_at) as last_updated
            FROM latest_status
            GROUP BY cpo_name, cpo_slug
            ORDER BY COUNT(*) DESC
        """)

        rows = cursor.fetchall()
        conn.close()

        if not rows:
            return None

        results = []
        for row in rows:
            cpo_name, cpo_slug, total, available, in_use, oos, offline, last_updated = row
            usable = available + in_use
            util_pct = (in_use / usable * 100) if usable > 0 else 0
            avail_pct = (usable / total * 100) if total > 0 else 0

            results.append({
                "cpo_name": cpo_name or "Unknown",
                "slug": cpo_slug,
                "total_connectors": total,
                "available": available,
                "in_use": in_use,
                "out_of_service": oos,
                "offline": offline,
                "utilisation_percent": round(util_pct, 1),
                "availability_percent": round(avail_pct, 1),
                "last_updated": last_updated.isoformat() if last_updated else None,
            })

        return results
    except Exception as e:
        print(f"Supabase query error: {e}")
        return None
    finally:
        try:
            conn.close()
        except:
            pass


# Try to load SQLite storage for collected data
_sqlite_storage = None

def get_sqlite_storage():
    """Get SQLite storage if available and has data."""
    global _sqlite_storage
    if _sqlite_storage is not None:
        return _sqlite_storage

    try:
        import sqlite3
        from pathlib import Path

        db_path = Path(SQLITE_DB_PATH)
        if not db_path.exists():
            return None

        # Check if we have any data
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM status_snapshots")
        count = cursor.fetchone()[0]
        conn.close()

        if count > 0:
            _sqlite_storage = db_path
            return _sqlite_storage
    except Exception:
        pass

    return None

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


class LiveNetworkStatus(BaseModel):
    """Real-time network status for a CPO."""
    cpo_name: str
    slug: str
    total_connectors: int
    available: int
    in_use: int
    out_of_service: int
    offline: int
    utilisation_percent: float  # in_use / (available + in_use) * 100
    availability_percent: float  # (available + in_use) / total * 100
    last_updated: str


class EVSESessionData(BaseModel):
    """Session data for an EVSE."""
    evse_id: str
    site_name: str
    cpo_name: str
    connector_count: int
    sessions_today: int
    sessions_yesterday: int
    sessions_7day_avg: float
    avg_session_duration_mins: float
    total_energy_kwh: Optional[float] = None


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


def generate_demo_live_status() -> list[LiveNetworkStatus]:
    """Generate real-time network status for each CPO."""
    cpos = [
        ("Gridserve Electric Highway", "gridserve", 380),
        ("Ionity", "ionity", 312),
        ("BP Pulse", "bp-pulse", 420),
        ("Instavolt", "instavolt", 900),
        ("Tesla Supercharger", "tesla", 680),
        ("Shell Recharge", "shell-recharge", 180),
        ("Osprey", "osprey", 240),
        ("Fastned", "fastned", 100),
        ("MFG EV Power", "mfg", 180),
        ("GeniePoint", "geniepoint", 160),
    ]

    now = datetime.utcnow()
    hour = now.hour
    # Higher utilisation during day
    base_util = 0.25 + 0.35 * max(0, 1 - abs(hour - 14) / 10)

    data = []
    for name, slug, total in cpos:
        # Vary by CPO
        cpo_factor = {"tesla": 1.3, "ionity": 1.2, "gridserve": 1.1}.get(slug, 1.0)
        util_rate = min(0.85, base_util * cpo_factor * random.uniform(0.8, 1.2))

        available = int(total * random.uniform(0.55, 0.75))
        in_use = int(total * util_rate * random.uniform(0.9, 1.1))
        oos = int(total * random.uniform(0.02, 0.06))
        offline = max(0, total - available - in_use - oos)

        # Recalculate to ensure total matches
        actual_total = available + in_use + oos + offline

        usable = available + in_use
        util_pct = (in_use / usable * 100) if usable > 0 else 0
        avail_pct = (usable / actual_total * 100) if actual_total > 0 else 0

        data.append(LiveNetworkStatus(
            cpo_name=name,
            slug=slug,
            total_connectors=actual_total,
            available=available,
            in_use=in_use,
            out_of_service=oos,
            offline=offline,
            utilisation_percent=round(util_pct, 1),
            availability_percent=round(avail_pct, 1),
            last_updated=now.isoformat(),
        ))

    return sorted(data, key=lambda x: x.utilisation_percent, reverse=True)


def generate_demo_evse_sessions() -> list[EVSESessionData]:
    """Generate session data per EVSE."""
    evses = [
        # (evse_id, site_name, cpo_name, connector_count)
        ("GS-RUG-001", "Rugby Services", "Gridserve", 4),
        ("GS-RUG-002", "Rugby Services", "Gridserve", 4),
        ("GS-COB-001", "Cobham Services", "Gridserve", 6),
        ("GS-COB-002", "Cobham Services", "Gridserve", 6),
        ("ION-WET-001", "Wetherby Services", "Ionity", 6),
        ("ION-BEA-001", "Beaconsfield Services", "Ionity", 6),
        ("ION-GLA-001", "Ionity Glasgow", "Ionity", 6),
        ("BP-SMM-001", "South Mimms", "BP Pulse", 5),
        ("BP-SMM-002", "South Mimms", "BP Pulse", 5),
        ("BP-CAR-001", "BP Pulse Cardiff", "BP Pulse", 4),
        ("INS-PUR-001", "Tesco Purley", "Instavolt", 2),
        ("INS-MAN-001", "Lidl Manchester", "Instavolt", 2),
        ("INS-LEE-001", "McDonalds Leeds", "Instavolt", 2),
        ("INS-SWA-001", "Instavolt Swansea", "Instavolt", 2),
        ("TSL-PRK-001", "Tesla London Park Royal", "Tesla", 10),
        ("TSL-PRK-002", "Tesla London Park Royal", "Tesla", 10),
        ("TSL-REA-001", "Tesla Reading", "Tesla", 6),
        ("TSL-REA-002", "Tesla Reading", "Tesla", 6),
        ("TSL-BRI-001", "Tesla Bristol", "Tesla", 8),
        ("TSL-BRI-002", "Tesla Bristol", "Tesla", 8),
        ("TSL-EDI-001", "Tesla Edinburgh", "Tesla", 6),
        ("TSL-MAN-001", "Tesla Manchester Trafford", "Tesla", 12),
        ("TSL-MAN-002", "Tesla Manchester Trafford", "Tesla", 12),
        ("TSL-CAM-001", "Tesla Cambridge", "Tesla", 8),
        ("SHL-FUL-001", "Shell Fulham", "Shell Recharge", 6),
        ("OSP-CRO-001", "Osprey Croydon", "Osprey", 4),
        ("OSP-LIV-001", "Osprey Liverpool", "Osprey", 4),
        ("FST-SUN-001", "Fastned Sunderland", "Fastned", 4),
        ("MFG-GRA-001", "MFG Grantham", "MFG EV Power", 6),
        ("GEN-NOR-001", "GeniePoint Norwich", "GeniePoint", 2),
    ]

    data = []
    for evse_id, site_name, cpo_name, connectors in evses:
        # Base sessions depends on connector count and CPO popularity
        cpo_factor = {"Tesla": 1.4, "Ionity": 1.3, "Gridserve": 1.2, "Instavolt": 1.0}.get(cpo_name, 0.9)
        base_sessions = connectors * 3 * cpo_factor

        sessions_today = int(base_sessions * random.uniform(0.7, 1.3))
        sessions_yesterday = int(base_sessions * random.uniform(0.8, 1.2))
        sessions_7day_avg = round(base_sessions * random.uniform(0.9, 1.1), 1)

        # Average session duration (20-45 mins for ultra-rapid)
        avg_duration = random.uniform(22, 42)

        # Estimate energy: ~1kWh per minute at ~150kW average
        avg_power = random.uniform(80, 180)
        total_energy = sessions_today * avg_duration * (avg_power / 60)

        data.append(EVSESessionData(
            evse_id=evse_id,
            site_name=site_name,
            cpo_name=cpo_name,
            connector_count=connectors,
            sessions_today=sessions_today,
            sessions_yesterday=sessions_yesterday,
            sessions_7day_avg=sessions_7day_avg,
            avg_session_duration_mins=round(avg_duration, 1),
            total_energy_kwh=round(total_energy, 1),
        ))

    return sorted(data, key=lambda x: x.sessions_today, reverse=True)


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


@app.get("/api/live-status", response_model=list[LiveNetworkStatus])
async def get_live_status():
    """Get real-time network status for all CPOs.

    Shows current utilisation percentage across each network.
    Uses collected data if available, falls back to demo data.
    """
    # Try Supabase first (cloud database with collected data)
    supabase_data = query_supabase_live_status()
    if supabase_data:
        return [LiveNetworkStatus(**item) for item in supabase_data]

    # Try SQLite collected data
    db_path = get_sqlite_storage()
    if db_path:
        try:
            import sqlite3
            conn = sqlite3.connect(db_path)
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()

            cursor.execute("""
                WITH latest_status AS (
                    SELECT
                        cpo_slug,
                        evse_id,
                        status,
                        MAX(captured_at) as captured_at
                    FROM status_snapshots
                    WHERE captured_at >= datetime('now', '-1 hour')
                    GROUP BY cpo_slug, evse_id
                )
                SELECT
                    cpo_slug,
                    COUNT(*) as total_connectors,
                    SUM(CASE WHEN status = 'available' THEN 1 ELSE 0 END) as available,
                    SUM(CASE WHEN status = 'occupied' THEN 1 ELSE 0 END) as in_use,
                    SUM(CASE WHEN status = 'out_of_service' THEN 1 ELSE 0 END) as out_of_service,
                    SUM(CASE WHEN status IN ('unknown', 'offline') THEN 1 ELSE 0 END) as offline,
                    MAX(captured_at) as last_updated
                FROM latest_status
                GROUP BY cpo_slug
            """)

            rows = cursor.fetchall()
            conn.close()

            if rows:
                # CPO name mapping
                cpo_names = {
                    "openchargemap": "Open Charge Map",
                    "uk-ncr": "UK National Registry",
                    "gridserve": "Gridserve Electric Highway",
                    "ionity": "Ionity",
                    "bp-pulse": "BP Pulse",
                    "instavolt": "Instavolt",
                    "tesla": "Tesla Supercharger",
                }

                data = []
                for row in rows:
                    total = row["total_connectors"]
                    available = row["available"]
                    in_use = row["in_use"]
                    usable = available + in_use

                    util_pct = (in_use / usable * 100) if usable > 0 else 0
                    avail_pct = (usable / total * 100) if total > 0 else 0

                    data.append(LiveNetworkStatus(
                        cpo_name=cpo_names.get(row["cpo_slug"], row["cpo_slug"]),
                        slug=row["cpo_slug"],
                        total_connectors=total,
                        available=available,
                        in_use=in_use,
                        out_of_service=row["out_of_service"],
                        offline=row["offline"],
                        utilisation_percent=round(util_pct, 1),
                        availability_percent=round(avail_pct, 1),
                        last_updated=row["last_updated"],
                    ))

                return sorted(data, key=lambda x: x.utilisation_percent, reverse=True)
        except Exception:
            pass  # Fall through to demo data

    if DEMO_MODE:
        return generate_demo_live_status()

    engine = get_db_connection()
    if not engine:
        return generate_demo_live_status()

    return generate_demo_live_status()


@app.get("/api/evse-sessions", response_model=list[EVSESessionData])
async def get_evse_sessions(
    cpo: Optional[str] = Query(default=None),
    site: Optional[str] = Query(default=None),
):
    """Get session counts per EVSE.

    Shows daily charging sessions for each EVSE.
    """
    if DEMO_MODE:
        data = generate_demo_evse_sessions()
        # Filter if requested
        if cpo:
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
            filter_cpo = cpo_map.get(cpo)
            if filter_cpo:
                data = [d for d in data if d.cpo_name == filter_cpo]
        if site:
            data = [d for d in data if site.lower() in d.site_name.lower()]
        return data

    engine = get_db_connection()
    if not engine:
        return generate_demo_evse_sessions()

    # Real database query would go here
    return generate_demo_evse_sessions()


# For local development
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
