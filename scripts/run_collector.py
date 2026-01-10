#!/usr/bin/env python3
"""
Run the EV Charger Status Collector

This script starts the data collection process, polling configured
CPO endpoints and storing status snapshots.

Usage:
    python scripts/run_collector.py                    # Run with defaults
    python scripts/run_collector.py --once             # Poll once and exit
    python scripts/run_collector.py --sqlite           # Use SQLite storage
    python scripts/run_collector.py --interval 60      # Custom interval (seconds)
"""

import argparse
import json
import logging
import signal
import sys
import time
from pathlib import Path
from datetime import datetime

# Add src to path
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from collector.collector import StatusCollector, CollectorConfig
from collector.storage import SnapshotStorage, SQLiteStorage
from discovery.endpoints import get_verified_endpoints, CPOEndpoint, EndpointType, DataFormat

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)


def add_custom_endpoint(collector: StatusCollector, url: str, name: str, slug: str):
    """Add a custom endpoint from command line."""
    endpoint = CPOEndpoint(
        cpo_name=name,
        cpo_slug=slug,
        endpoint_url=url,
        endpoint_type=EndpointType.COMBINED,
        data_format=DataFormat.JSON,
        poll_interval_seconds=300,
        verified=False,
    )
    collector.add_endpoint(endpoint)


def on_snapshot(slug: str, snapshot: dict):
    """Callback when a snapshot is collected."""
    logger.info(f"Snapshot: {slug} - {snapshot['record_count']} records at {snapshot['captured_at']}")


def on_error(slug: str, error: str):
    """Callback when an endpoint has a fatal error."""
    logger.error(f"Endpoint error ({slug}): {error}")


def main():
    parser = argparse.ArgumentParser(description="Run EV charger status collector")
    parser.add_argument("--once", action="store_true", help="Poll once and exit")
    parser.add_argument("--interval", type=int, default=300, help="Default polling interval (seconds)")
    parser.add_argument("--sqlite", action="store_true", help="Use SQLite storage instead of files")
    parser.add_argument("--db-path", default="data/charger_status.db", help="SQLite database path")
    parser.add_argument("--snapshot-path", default="data/snapshots", help="Snapshot storage path")
    parser.add_argument("--add-url", help="Add a custom endpoint URL")
    parser.add_argument("--add-name", default="Custom", help="Name for custom endpoint")
    parser.add_argument("--add-slug", default="custom", help="Slug for custom endpoint")
    parser.add_argument("--verbose", "-v", action="store_true", help="Verbose logging")

    args = parser.parse_args()

    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)

    # Create configuration
    config = CollectorConfig(
        default_interval_seconds=args.interval,
        storage_path=args.snapshot_path,
    )

    # Create storage
    if args.sqlite:
        storage = SQLiteStorage(args.db_path)
        logger.info(f"Using SQLite storage: {args.db_path}")
    else:
        storage = SnapshotStorage(args.snapshot_path)
        logger.info(f"Using file storage: {args.snapshot_path}")

    # Create collector
    collector = StatusCollector(config, storage)
    collector.on_snapshot = on_snapshot
    collector.on_error = on_error

    # Add verified endpoints
    collector.add_verified_endpoints()
    logger.info(f"Added {len(collector.endpoints)} verified endpoints")

    # Add custom endpoint if specified
    if args.add_url:
        add_custom_endpoint(collector, args.add_url, args.add_name, args.add_slug)
        logger.info(f"Added custom endpoint: {args.add_url}")

    # Handle shutdown gracefully
    def signal_handler(signum, frame):
        logger.info("Shutdown signal received")
        collector.stop()
        sys.exit(0)

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    if args.once:
        # Single poll
        logger.info("Running single poll...")
        results = collector.poll_once()
        print(json.dumps({
            slug: {
                "success": data is not None,
                "records": len(data) if isinstance(data, list) else (
                    data.get("record_count") if isinstance(data, dict) else 0
                )
            }
            for slug, data in results.items()
        }, indent=2))
    else:
        # Continuous collection
        logger.info("Starting continuous collection (Ctrl+C to stop)")
        collector.start()

        # Keep main thread alive
        try:
            while True:
                time.sleep(60)
                status = collector.get_status()
                active = sum(1 for e in status["endpoints"].values() if e["active"])
                total_success = sum(e["total_successes"] for e in status["endpoints"].values())
                logger.info(f"Status: {active} active endpoints, {total_success} total successful polls")
        except KeyboardInterrupt:
            pass

        collector.stop()
        logger.info("Collector stopped")


if __name__ == "__main__":
    main()
