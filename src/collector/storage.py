"""
Snapshot Storage

Stores status snapshots for historical analysis.
Supports both file-based and database storage.
"""

import json
import gzip
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Iterator
from dataclasses import dataclass
import logging

logger = logging.getLogger(__name__)


@dataclass
class StatusRecord:
    """A single status record."""
    captured_at: datetime
    cpo_slug: str
    evse_id: str
    status: str
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    status_raw: Optional[str] = None
    connector_id: Optional[str] = None


class SnapshotStorage:
    """
    File-based snapshot storage.

    Stores snapshots as JSON files organized by date and CPO.
    Structure:
        data/snapshots/
            2025-01-10/
                openchargemap/
                    2025-01-10T12-00-00.json
                    2025-01-10T12-05-00.json
                gridserve/
                    2025-01-10T12-00-00.json
    """

    def __init__(self, base_path: str = "data/snapshots"):
        self.base_path = Path(base_path)
        self.base_path.mkdir(parents=True, exist_ok=True)

    def store_snapshot(self, snapshot: dict):
        """Store a snapshot to disk."""
        captured_at = datetime.fromisoformat(snapshot["captured_at"].replace("Z", "+00:00"))
        cpo_slug = snapshot["cpo_slug"]

        # Create directory structure
        date_dir = self.base_path / captured_at.strftime("%Y-%m-%d") / cpo_slug
        date_dir.mkdir(parents=True, exist_ok=True)

        # Create filename
        filename = captured_at.strftime("%Y-%m-%dT%H-%M-%S") + ".json"
        filepath = date_dir / filename

        # Write snapshot
        with open(filepath, "w") as f:
            json.dump(snapshot, f)

        logger.debug(f"Stored snapshot: {filepath}")
        return filepath

    def list_snapshots(self, cpo_slug: str = None, date: str = None) -> Iterator[Path]:
        """List all snapshot files, optionally filtered."""
        if date:
            date_dirs = [self.base_path / date]
        else:
            date_dirs = sorted(self.base_path.glob("*"))

        for date_dir in date_dirs:
            if not date_dir.is_dir():
                continue

            if cpo_slug:
                cpo_dirs = [date_dir / cpo_slug]
            else:
                cpo_dirs = sorted(date_dir.glob("*"))

            for cpo_dir in cpo_dirs:
                if not cpo_dir.is_dir():
                    continue

                for snapshot_file in sorted(cpo_dir.glob("*.json")):
                    yield snapshot_file

    def load_snapshot(self, filepath: Path) -> dict:
        """Load a snapshot from disk."""
        with open(filepath) as f:
            return json.load(f)

    def get_records(self, cpo_slug: str = None, date: str = None) -> Iterator[StatusRecord]:
        """Iterate over all status records."""
        for filepath in self.list_snapshots(cpo_slug, date):
            snapshot = self.load_snapshot(filepath)
            captured_at = datetime.fromisoformat(snapshot["captured_at"].replace("Z", "+00:00"))

            for record in snapshot.get("records", []):
                if not record.get("evse_id"):
                    continue

                yield StatusRecord(
                    captured_at=captured_at,
                    cpo_slug=snapshot["cpo_slug"],
                    evse_id=record["evse_id"],
                    status=record.get("status", "unknown"),
                    latitude=record.get("latitude"),
                    longitude=record.get("longitude"),
                    status_raw=str(record.get("status_raw", "")),
                )

    def compress_old_snapshots(self, days_old: int = 7):
        """Compress snapshots older than N days."""
        cutoff = datetime.now(timezone.utc).date()

        for date_dir in sorted(self.base_path.glob("*")):
            if not date_dir.is_dir():
                continue

            try:
                dir_date = datetime.strptime(date_dir.name, "%Y-%m-%d").date()
                if (cutoff - dir_date).days > days_old:
                    self._compress_directory(date_dir)
            except ValueError:
                continue

    def _compress_directory(self, directory: Path):
        """Compress all JSON files in a directory."""
        for json_file in directory.rglob("*.json"):
            gz_file = json_file.with_suffix(".json.gz")
            if not gz_file.exists():
                with open(json_file, "rb") as f_in:
                    with gzip.open(gz_file, "wb") as f_out:
                        f_out.write(f_in.read())
                json_file.unlink()
                logger.info(f"Compressed: {json_file}")


class SQLiteStorage:
    """
    SQLite-based storage for local development.

    For production, use TimescaleDB (see database schema below).
    """

    def __init__(self, db_path: str = "data/charger_status.db"):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _init_db(self):
        """Initialize database schema."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        cursor.executescript("""
            -- Status snapshots table
            CREATE TABLE IF NOT EXISTS status_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                captured_at TIMESTAMP NOT NULL,
                cpo_slug VARCHAR(50) NOT NULL,
                evse_id VARCHAR(100) NOT NULL,
                connector_id VARCHAR(100),
                status VARCHAR(20) NOT NULL,
                status_raw TEXT,
                latitude REAL,
                longitude REAL,
                raw_data TEXT
            );

            -- Indexes for common queries
            CREATE INDEX IF NOT EXISTS idx_snapshots_time
                ON status_snapshots(captured_at);
            CREATE INDEX IF NOT EXISTS idx_snapshots_cpo
                ON status_snapshots(cpo_slug, captured_at);
            CREATE INDEX IF NOT EXISTS idx_snapshots_evse
                ON status_snapshots(evse_id, captured_at);

            -- Derived sessions table
            CREATE TABLE IF NOT EXISTS charging_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                cpo_slug VARCHAR(50) NOT NULL,
                evse_id VARCHAR(100) NOT NULL,
                session_start TIMESTAMP NOT NULL,
                session_end TIMESTAMP,
                duration_seconds INTEGER,
                is_complete BOOLEAN DEFAULT FALSE
            );

            CREATE INDEX IF NOT EXISTS idx_sessions_evse
                ON charging_sessions(evse_id, session_start);

            -- Hourly aggregates
            CREATE TABLE IF NOT EXISTS hourly_stats (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                hour_start TIMESTAMP NOT NULL,
                cpo_slug VARCHAR(50) NOT NULL,
                evse_id VARCHAR(100),
                total_snapshots INTEGER,
                available_count INTEGER,
                occupied_count INTEGER,
                out_of_service_count INTEGER,
                unknown_count INTEGER,
                utilisation_rate REAL,
                availability_rate REAL,
                UNIQUE(hour_start, cpo_slug, evse_id)
            );
        """)

        conn.commit()
        conn.close()

    def store_snapshot(self, snapshot: dict):
        """Store a snapshot in the database."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        captured_at = snapshot["captured_at"]
        cpo_slug = snapshot["cpo_slug"]

        for record in snapshot.get("records", []):
            if not record.get("evse_id"):
                continue

            cursor.execute("""
                INSERT INTO status_snapshots
                (captured_at, cpo_slug, evse_id, status, status_raw, latitude, longitude, raw_data)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                captured_at,
                cpo_slug,
                record["evse_id"],
                record.get("status", "unknown"),
                str(record.get("status_raw", "")),
                record.get("latitude"),
                record.get("longitude"),
                json.dumps(record.get("raw")) if record.get("raw") else None,
            ))

        conn.commit()
        conn.close()

    def get_latest_status(self, cpo_slug: str = None) -> list[dict]:
        """Get the most recent status for each EVSE."""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()

        query = """
            SELECT
                cpo_slug,
                evse_id,
                status,
                latitude,
                longitude,
                MAX(captured_at) as captured_at
            FROM status_snapshots
            WHERE 1=1
        """
        params = []

        if cpo_slug:
            query += " AND cpo_slug = ?"
            params.append(cpo_slug)

        query += " GROUP BY cpo_slug, evse_id"

        cursor.execute(query, params)
        rows = cursor.fetchall()
        conn.close()

        return [dict(row) for row in rows]

    def get_status_history(self, evse_id: str, hours: int = 24) -> list[dict]:
        """Get status history for an EVSE."""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()

        cursor.execute("""
            SELECT captured_at, status, status_raw
            FROM status_snapshots
            WHERE evse_id = ?
            AND captured_at >= datetime('now', ?)
            ORDER BY captured_at
        """, (evse_id, f"-{hours} hours"))

        rows = cursor.fetchall()
        conn.close()

        return [dict(row) for row in rows]

    def derive_sessions(self):
        """
        Derive charging sessions from status transitions.

        A session is:
        - Start: status changes TO 'occupied'
        - End: status changes FROM 'occupied'
        """
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        # Find status transitions
        cursor.execute("""
            WITH status_changes AS (
                SELECT
                    cpo_slug,
                    evse_id,
                    captured_at,
                    status,
                    LAG(status) OVER (PARTITION BY evse_id ORDER BY captured_at) as prev_status,
                    LAG(captured_at) OVER (PARTITION BY evse_id ORDER BY captured_at) as prev_time
                FROM status_snapshots
            )
            SELECT
                cpo_slug,
                evse_id,
                prev_time as session_start,
                captured_at as session_end,
                CAST((julianday(captured_at) - julianday(prev_time)) * 86400 AS INTEGER) as duration_seconds
            FROM status_changes
            WHERE prev_status = 'occupied' AND status != 'occupied'
            AND prev_time IS NOT NULL
        """)

        sessions = cursor.fetchall()

        for session in sessions:
            cursor.execute("""
                INSERT OR IGNORE INTO charging_sessions
                (cpo_slug, evse_id, session_start, session_end, duration_seconds, is_complete)
                VALUES (?, ?, ?, ?, ?, TRUE)
            """, session)

        conn.commit()
        conn.close()

        return len(sessions)

    def compute_hourly_stats(self):
        """Compute hourly aggregated statistics."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        cursor.execute("""
            INSERT OR REPLACE INTO hourly_stats
            (hour_start, cpo_slug, evse_id, total_snapshots,
             available_count, occupied_count, out_of_service_count, unknown_count,
             utilisation_rate, availability_rate)
            SELECT
                strftime('%Y-%m-%d %H:00:00', captured_at) as hour_start,
                cpo_slug,
                evse_id,
                COUNT(*) as total_snapshots,
                SUM(CASE WHEN status = 'available' THEN 1 ELSE 0 END) as available_count,
                SUM(CASE WHEN status = 'occupied' THEN 1 ELSE 0 END) as occupied_count,
                SUM(CASE WHEN status = 'out_of_service' THEN 1 ELSE 0 END) as out_of_service_count,
                SUM(CASE WHEN status = 'unknown' THEN 1 ELSE 0 END) as unknown_count,
                CAST(SUM(CASE WHEN status = 'occupied' THEN 1 ELSE 0 END) AS REAL) /
                    NULLIF(SUM(CASE WHEN status IN ('available', 'occupied') THEN 1 ELSE 0 END), 0) as utilisation_rate,
                CAST(SUM(CASE WHEN status IN ('available', 'occupied') THEN 1 ELSE 0 END) AS REAL) /
                    NULLIF(COUNT(*), 0) as availability_rate
            FROM status_snapshots
            GROUP BY strftime('%Y-%m-%d %H:00:00', captured_at), cpo_slug, evse_id
        """)

        conn.commit()
        conn.close()

    def get_network_utilisation(self) -> list[dict]:
        """Get current utilisation by network."""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()

        cursor.execute("""
            WITH latest AS (
                SELECT
                    cpo_slug,
                    evse_id,
                    status,
                    MAX(captured_at) as captured_at
                FROM status_snapshots
                GROUP BY cpo_slug, evse_id
            )
            SELECT
                cpo_slug,
                COUNT(*) as total_evses,
                SUM(CASE WHEN status = 'available' THEN 1 ELSE 0 END) as available,
                SUM(CASE WHEN status = 'occupied' THEN 1 ELSE 0 END) as occupied,
                SUM(CASE WHEN status = 'out_of_service' THEN 1 ELSE 0 END) as out_of_service,
                SUM(CASE WHEN status = 'unknown' THEN 1 ELSE 0 END) as unknown,
                CAST(SUM(CASE WHEN status = 'occupied' THEN 1 ELSE 0 END) AS REAL) /
                    NULLIF(SUM(CASE WHEN status IN ('available', 'occupied') THEN 1 ELSE 0 END), 0) * 100 as utilisation_percent,
                MAX(captured_at) as last_updated
            FROM latest
            GROUP BY cpo_slug
        """)

        rows = cursor.fetchall()
        conn.close()

        return [dict(row) for row in rows]


# =============================================================================
# TimescaleDB Schema (for production deployment)
# =============================================================================

TIMESCALEDB_SCHEMA = """
-- Enable TimescaleDB extension
CREATE EXTENSION IF NOT EXISTS timescaledb;

-- Main status snapshots table
CREATE TABLE IF NOT EXISTS status_snapshots (
    captured_at TIMESTAMPTZ NOT NULL,
    cpo_slug VARCHAR(50) NOT NULL,
    evse_id VARCHAR(100) NOT NULL,
    connector_id VARCHAR(100),
    status VARCHAR(20) NOT NULL,
    status_raw TEXT,
    latitude DOUBLE PRECISION,
    longitude DOUBLE PRECISION,
    raw_data JSONB
);

-- Convert to hypertable for efficient time-series queries
SELECT create_hypertable('status_snapshots', 'captured_at',
    chunk_time_interval => INTERVAL '1 day',
    if_not_exists => TRUE
);

-- Indexes
CREATE INDEX IF NOT EXISTS idx_snapshots_cpo_time
    ON status_snapshots (cpo_slug, captured_at DESC);
CREATE INDEX IF NOT EXISTS idx_snapshots_evse_time
    ON status_snapshots (evse_id, captured_at DESC);

-- Retention policy: Keep raw snapshots for 90 days
SELECT add_retention_policy('status_snapshots', INTERVAL '90 days', if_not_exists => TRUE);

-- Continuous aggregate for hourly stats
CREATE MATERIALIZED VIEW IF NOT EXISTS hourly_status_stats
WITH (timescaledb.continuous) AS
SELECT
    time_bucket('1 hour', captured_at) AS hour_start,
    cpo_slug,
    evse_id,
    COUNT(*) AS total_snapshots,
    COUNT(*) FILTER (WHERE status = 'available') AS available_count,
    COUNT(*) FILTER (WHERE status = 'occupied') AS occupied_count,
    COUNT(*) FILTER (WHERE status = 'out_of_service') AS out_of_service_count,
    COUNT(*) FILTER (WHERE status = 'unknown') AS unknown_count
FROM status_snapshots
GROUP BY hour_start, cpo_slug, evse_id
WITH NO DATA;

-- Refresh policy for continuous aggregate
SELECT add_continuous_aggregate_policy('hourly_status_stats',
    start_offset => INTERVAL '3 hours',
    end_offset => INTERVAL '1 hour',
    schedule_interval => INTERVAL '1 hour',
    if_not_exists => TRUE
);

-- Derived sessions table
CREATE TABLE IF NOT EXISTS charging_sessions (
    id BIGSERIAL,
    cpo_slug VARCHAR(50) NOT NULL,
    evse_id VARCHAR(100) NOT NULL,
    session_start TIMESTAMPTZ NOT NULL,
    session_end TIMESTAMPTZ,
    duration_seconds INTEGER,
    estimated BOOLEAN DEFAULT TRUE,
    PRIMARY KEY (session_start, evse_id)
);

SELECT create_hypertable('charging_sessions', 'session_start',
    chunk_time_interval => INTERVAL '7 days',
    if_not_exists => TRUE
);

-- Function to derive sessions from status changes
CREATE OR REPLACE FUNCTION derive_charging_sessions(lookback_hours INTEGER DEFAULT 24)
RETURNS INTEGER AS $$
DECLARE
    sessions_created INTEGER;
BEGIN
    WITH status_changes AS (
        SELECT
            cpo_slug,
            evse_id,
            captured_at,
            status,
            LAG(status) OVER (PARTITION BY evse_id ORDER BY captured_at) as prev_status,
            LAG(captured_at) OVER (PARTITION BY evse_id ORDER BY captured_at) as prev_time
        FROM status_snapshots
        WHERE captured_at >= NOW() - (lookback_hours || ' hours')::INTERVAL
    ),
    new_sessions AS (
        SELECT
            cpo_slug,
            evse_id,
            prev_time as session_start,
            captured_at as session_end,
            EXTRACT(EPOCH FROM (captured_at - prev_time))::INTEGER as duration_seconds
        FROM status_changes
        WHERE prev_status = 'occupied' AND status != 'occupied'
        AND prev_time IS NOT NULL
    )
    INSERT INTO charging_sessions (cpo_slug, evse_id, session_start, session_end, duration_seconds, estimated)
    SELECT cpo_slug, evse_id, session_start, session_end, duration_seconds, TRUE
    FROM new_sessions
    ON CONFLICT (session_start, evse_id) DO NOTHING;

    GET DIAGNOSTICS sessions_created = ROW_COUNT;
    RETURN sessions_created;
END;
$$ LANGUAGE plpgsql;

-- View for current network status
CREATE OR REPLACE VIEW live_network_status AS
WITH latest_status AS (
    SELECT DISTINCT ON (cpo_slug, evse_id)
        cpo_slug,
        evse_id,
        status,
        captured_at
    FROM status_snapshots
    WHERE captured_at >= NOW() - INTERVAL '1 hour'
    ORDER BY cpo_slug, evse_id, captured_at DESC
)
SELECT
    cpo_slug,
    COUNT(*) as total_evses,
    COUNT(*) FILTER (WHERE status = 'available') as available,
    COUNT(*) FILTER (WHERE status = 'occupied') as in_use,
    COUNT(*) FILTER (WHERE status = 'out_of_service') as out_of_service,
    COUNT(*) FILTER (WHERE status IN ('unknown', 'offline')) as offline,
    ROUND(
        100.0 * COUNT(*) FILTER (WHERE status = 'occupied') /
        NULLIF(COUNT(*) FILTER (WHERE status IN ('available', 'occupied')), 0),
        1
    ) as utilisation_percent,
    ROUND(
        100.0 * COUNT(*) FILTER (WHERE status IN ('available', 'occupied')) /
        NULLIF(COUNT(*), 0),
        1
    ) as availability_percent,
    MAX(captured_at) as last_updated
FROM latest_status
GROUP BY cpo_slug;
"""
