#!/usr/bin/env python3
"""
Collect charger data and store in Supabase.

This script is designed to run in GitHub Actions on a schedule.
It polls public CPO endpoints and stores status snapshots in Supabase PostgreSQL.

Environment variables:
    SUPABASE_DB_URL: PostgreSQL connection string from Supabase
"""

import os
import sys
import json
from datetime import datetime, timezone
from typing import Optional
import httpx

# Environment variables
DATABASE_URL = os.environ.get("SUPABASE_DB_URL")
OCM_API_KEY = os.environ.get("OCM_API_KEY")

# Request configuration
HEADERS = {
    "User-Agent": "EVChargerResearch/1.0 (github.com/md108sv/CPO-APP)",
    "Accept": "application/json",
}
TIMEOUT = 30.0


def get_db_connection():
    """Get database connection."""
    if not DATABASE_URL:
        print("ERROR: SUPABASE_DB_URL not set")
        return None

    try:
        import psycopg2
        # Supabase requires SSL
        conn = psycopg2.connect(DATABASE_URL, sslmode='require')
        print("Successfully connected to database")
        return conn
    except Exception as e:
        print(f"ERROR: Failed to connect to database: {e}")
        return None


def init_database(conn):
    """Initialize database tables if they don't exist."""
    cursor = conn.cursor()

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS status_snapshots (
            id BIGSERIAL PRIMARY KEY,
            captured_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            cpo_slug VARCHAR(50) NOT NULL,
            cpo_name VARCHAR(100),
            evse_id VARCHAR(200) NOT NULL,
            status VARCHAR(30) NOT NULL,
            status_raw TEXT,
            latitude DOUBLE PRECISION,
            longitude DOUBLE PRECISION,
            power_kw DOUBLE PRECISION,
            connector_type VARCHAR(50),
            site_name TEXT,
            address TEXT
        );

        CREATE INDEX IF NOT EXISTS idx_snapshots_captured
            ON status_snapshots(captured_at DESC);
        CREATE INDEX IF NOT EXISTS idx_snapshots_cpo_time
            ON status_snapshots(cpo_slug, captured_at DESC);
        CREATE INDEX IF NOT EXISTS idx_snapshots_evse
            ON status_snapshots(evse_id, captured_at DESC);
    """)

    conn.commit()
    print("Database initialized")


def fetch_open_charge_map() -> list[dict]:
    """Fetch data from Open Charge Map API."""
    url = "https://api.openchargemap.io/v3/poi/"
    params = {
        "output": "json",
        "countrycode": "GB",
        "maxresults": 5000,
        "compact": "true",
        "verbose": "false",
        "minpowerkw": 100,  # Ultra-rapid chargers only (100kW+)
    }

    # Add API key if available
    if OCM_API_KEY:
        params["key"] = OCM_API_KEY
        print("Using OCM API key")
    else:
        print("Warning: No OCM_API_KEY set - API may reject requests")

    try:
        with httpx.Client(timeout=TIMEOUT) as client:
            response = client.get(url, params=params, headers=HEADERS)
            response.raise_for_status()
            data = response.json()
            print(f"Open Charge Map: Fetched {len(data)} locations")
            return data
    except Exception as e:
        print(f"Open Charge Map: Failed - {e}")
        return []


def normalize_ocm_record(record: dict) -> list[dict]:
    """Normalize Open Charge Map record to our schema."""
    results = []

    location_id = record.get("ID")
    address_info = record.get("AddressInfo", {})
    connections = record.get("Connections", [])

    lat = address_info.get("Latitude")
    lon = address_info.get("Longitude")
    site_name = address_info.get("Title", "")
    address = ", ".join(filter(None, [
        address_info.get("AddressLine1"),
        address_info.get("Town"),
        address_info.get("Postcode"),
    ]))

    # Get operator name
    operator = record.get("OperatorInfo", {})
    operator_name = operator.get("Title", "Unknown")

    # Map operator to our CPO slugs
    cpo_slug = "openchargemap"
    cpo_name = operator_name

    # Status mapping
    status_type = record.get("StatusType", {})
    status_title = status_type.get("Title", "Unknown") if status_type else "Unknown"

    status_map = {
        "Operational": "available",
        "Available": "available",
        "In Use": "occupied",
        "Not Operational": "out_of_service",
        "Planned For Future Date": "unknown",
        "Unknown": "unknown",
    }
    status = status_map.get(status_title, "unknown")

    # Create a record for each connection
    for i, conn in enumerate(connections):
        conn_type = conn.get("ConnectionType", {})
        power = conn.get("PowerKW")

        results.append({
            "evse_id": f"OCM-{location_id}-{i}",
            "cpo_slug": cpo_slug,
            "cpo_name": cpo_name,
            "status": status,
            "status_raw": status_title,
            "latitude": lat,
            "longitude": lon,
            "power_kw": power,
            "connector_type": conn_type.get("Title") if conn_type else None,
            "site_name": site_name,
            "address": address,
        })

    # If no connections, create one record for the location
    if not connections:
        results.append({
            "evse_id": f"OCM-{location_id}",
            "cpo_slug": cpo_slug,
            "cpo_name": cpo_name,
            "status": status,
            "status_raw": status_title,
            "latitude": lat,
            "longitude": lon,
            "power_kw": None,
            "connector_type": None,
            "site_name": site_name,
            "address": address,
        })

    return results


def store_snapshots(conn, records: list[dict]):
    """Store records in database."""
    if not records:
        return 0

    cursor = conn.cursor()
    now = datetime.now(timezone.utc)

    inserted = 0
    for record in records:
        try:
            cursor.execute("""
                INSERT INTO status_snapshots
                (captured_at, cpo_slug, cpo_name, evse_id, status, status_raw,
                 latitude, longitude, power_kw, connector_type, site_name, address)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (
                now,
                record["cpo_slug"],
                record.get("cpo_name"),
                record["evse_id"],
                record["status"],
                record.get("status_raw"),
                record.get("latitude"),
                record.get("longitude"),
                record.get("power_kw"),
                record.get("connector_type"),
                record.get("site_name"),
                record.get("address"),
            ))
            inserted += 1
        except Exception as e:
            print(f"Failed to insert record: {e}")
            continue

    conn.commit()
    return inserted


def cleanup_old_data(conn, days: int = 30):
    """Delete data older than N days to stay within free tier limits."""
    cursor = conn.cursor()
    cursor.execute("""
        DELETE FROM status_snapshots
        WHERE captured_at < NOW() - INTERVAL '%s days'
    """, (days,))
    deleted = cursor.rowcount
    conn.commit()
    if deleted > 0:
        print(f"Cleaned up {deleted} old records")


def main():
    print(f"Starting data collection at {datetime.now(timezone.utc).isoformat()}")

    # Connect to database
    conn = get_db_connection()
    if not conn:
        print("Failed to connect to database")
        sys.exit(1)

    try:
        # Initialize tables
        init_database(conn)

        # Fetch and store Open Charge Map data
        ocm_data = fetch_open_charge_map()
        if ocm_data:
            records = []
            for location in ocm_data:
                records.extend(normalize_ocm_record(location))

            inserted = store_snapshots(conn, records)
            print(f"Stored {inserted} records from Open Charge Map")

        # Cleanup old data
        cleanup_old_data(conn, days=30)

        print("Collection complete!")

    finally:
        conn.close()


if __name__ == "__main__":
    main()
