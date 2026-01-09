"""
Utilisation calculation engine.

This module provides the core logic for calculating charger utilisation
from time-series status data.

Key Metrics:
- Utilisation Rate: occupied / (available + occupied)
- Availability Rate: (available + occupied) / total time
- Reliability Rate: 1 - (out_of_service + offline) / total time

Edge Cases Handled:
- Missing data gaps
- Status flapping (rapid status changes)
- Offline chargers
- Timezone handling
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum
from typing import Iterator

import structlog

from src.connectors.schemas import StatusEnum

logger = structlog.get_logger(__name__)


class StatusCategory(str, Enum):
    """Categorised status for utilisation calculations."""

    AVAILABLE = "available"  # Ready for use
    OCCUPIED = "occupied"  # In use (charging)
    UNAVAILABLE = "unavailable"  # Out of service / faulted
    OFFLINE = "offline"  # No data / unknown
    RESERVED = "reserved"  # Reserved but not charging


# Map raw statuses to categories
STATUS_CATEGORY_MAP = {
    StatusEnum.AVAILABLE: StatusCategory.AVAILABLE,
    StatusEnum.OCCUPIED: StatusCategory.OCCUPIED,
    StatusEnum.CHARGING: StatusCategory.OCCUPIED,
    StatusEnum.RESERVED: StatusCategory.RESERVED,
    StatusEnum.OUT_OF_SERVICE: StatusCategory.UNAVAILABLE,
    StatusEnum.OFFLINE: StatusCategory.OFFLINE,
    StatusEnum.UNKNOWN: StatusCategory.OFFLINE,
    StatusEnum.INOPERATIVE: StatusCategory.UNAVAILABLE,
}


@dataclass
class StatusPeriod:
    """A period of time in a specific status."""

    status: StatusCategory
    start: datetime
    end: datetime
    is_interpolated: bool = False

    @property
    def duration_seconds(self) -> float:
        """Duration of this period in seconds."""
        return (self.end - self.start).total_seconds()


@dataclass
class HourlyMetrics:
    """Calculated metrics for one hour."""

    hour: datetime
    connector_id: str

    # Time breakdown (seconds)
    time_available: int = 0
    time_occupied: int = 0
    time_out_of_service: int = 0
    time_offline: int = 0
    time_reserved: int = 0

    # Derived metrics
    utilisation_rate: float = 0.0
    availability_rate: float = 0.0
    reliability_rate: float = 0.0

    # Session metrics
    session_count: int = 0
    avg_session_minutes: float | None = None

    # Data quality
    sample_count: int = 0
    data_completeness: float = 0.0
    has_gaps: bool = False

    @property
    def total_time(self) -> int:
        """Total accounted time in seconds."""
        return (
            self.time_available
            + self.time_occupied
            + self.time_out_of_service
            + self.time_offline
            + self.time_reserved
        )


@dataclass
class StatusEvent:
    """A single status observation."""

    timestamp: datetime
    connector_id: str
    status: StatusEnum
    raw_status: str | None = None
    is_interpolated: bool = False


class UtilisationCalculator:
    """
    Calculate utilisation metrics from status events.

    This class handles:
    - Converting point-in-time observations to time periods
    - Filling gaps with interpolated data
    - Detecting status flapping
    - Calculating aggregate metrics
    """

    # Configuration
    MAX_GAP_MINUTES: int = 30  # Max gap before interpolation
    MIN_STATUS_DURATION_SECONDS: int = 30  # Ignore rapid status changes
    EXPECTED_SAMPLES_PER_HOUR: int = 12  # Assuming 5-minute polling

    def __init__(
        self,
        max_gap_minutes: int | None = None,
        min_status_duration: int | None = None,
    ):
        """
        Initialize calculator.

        Args:
            max_gap_minutes: Maximum gap to interpolate (default 30)
            min_status_duration: Minimum status duration to count (default 30s)
        """
        self.max_gap = timedelta(minutes=max_gap_minutes or self.MAX_GAP_MINUTES)
        self.min_duration = timedelta(
            seconds=min_status_duration or self.MIN_STATUS_DURATION_SECONDS
        )

    def events_to_periods(
        self,
        events: list[StatusEvent],
        period_end: datetime | None = None,
    ) -> list[StatusPeriod]:
        """
        Convert status events to continuous time periods.

        Events are point-in-time observations. This method converts them
        to periods by assuming each status continues until the next event.

        Args:
            events: List of status events, should be sorted by timestamp
            period_end: End time for the last period (default: last event time)

        Returns:
            List of StatusPeriod objects
        """
        if not events:
            return []

        # Ensure sorted
        events = sorted(events, key=lambda e: e.timestamp)

        periods = []

        for i, event in enumerate(events):
            # Determine period end
            if i < len(events) - 1:
                end = events[i + 1].timestamp
            else:
                end = period_end or event.timestamp

            # Check for gaps
            gap = end - event.timestamp
            is_interpolated = False

            if gap > self.max_gap:
                # Large gap - mark as interpolated and cap the period
                end = event.timestamp + self.max_gap
                is_interpolated = True

            # Skip very short periods (flapping)
            if end - event.timestamp < self.min_duration:
                continue

            category = STATUS_CATEGORY_MAP.get(event.status, StatusCategory.OFFLINE)

            periods.append(
                StatusPeriod(
                    status=category,
                    start=event.timestamp,
                    end=end,
                    is_interpolated=is_interpolated or event.is_interpolated,
                )
            )

        return periods

    def calculate_hourly(
        self,
        connector_id: str,
        events: list[StatusEvent],
        hour_start: datetime,
    ) -> HourlyMetrics:
        """
        Calculate metrics for a specific hour.

        Args:
            connector_id: ID of the connector
            events: Status events for/around this hour
            hour_start: Start of the hour (truncated to hour)

        Returns:
            HourlyMetrics for the specified hour
        """
        hour_end = hour_start + timedelta(hours=1)

        metrics = HourlyMetrics(
            hour=hour_start,
            connector_id=connector_id,
            sample_count=len([e for e in events if hour_start <= e.timestamp < hour_end]),
        )

        # Convert to periods
        periods = self.events_to_periods(events, period_end=hour_end)

        # Track sessions (transitions to occupied)
        session_starts = []

        # Calculate time in each status category
        for period in periods:
            # Clip period to hour boundaries
            start = max(period.start, hour_start)
            end = min(period.end, hour_end)

            if start >= end:
                continue

            duration = int((end - start).total_seconds())

            if period.is_interpolated:
                metrics.has_gaps = True

            if period.status == StatusCategory.AVAILABLE:
                metrics.time_available += duration
            elif period.status == StatusCategory.OCCUPIED:
                metrics.time_occupied += duration
                # Track session starts
                if period.start >= hour_start and period.start < hour_end:
                    session_starts.append(period.start)
            elif period.status == StatusCategory.UNAVAILABLE:
                metrics.time_out_of_service += duration
            elif period.status == StatusCategory.OFFLINE:
                metrics.time_offline += duration
            elif period.status == StatusCategory.RESERVED:
                metrics.time_reserved += duration

        # Calculate derived metrics
        total_time = metrics.total_time
        if total_time == 0:
            total_time = 3600  # Full hour

        # Utilisation: occupied time as fraction of usable time
        usable_time = metrics.time_available + metrics.time_occupied
        if usable_time > 0:
            metrics.utilisation_rate = metrics.time_occupied / usable_time
        else:
            metrics.utilisation_rate = 0.0

        # Availability: usable time as fraction of total time
        metrics.availability_rate = usable_time / 3600

        # Reliability: non-fault time as fraction of total time
        fault_time = metrics.time_out_of_service + metrics.time_offline
        metrics.reliability_rate = 1.0 - (fault_time / 3600)

        # Session metrics
        metrics.session_count = len(session_starts)

        # Data completeness
        metrics.data_completeness = min(
            1.0, metrics.sample_count / self.EXPECTED_SAMPLES_PER_HOUR
        )

        # If no data at all, mark as offline
        if metrics.sample_count == 0:
            metrics.time_offline = 3600
            metrics.has_gaps = True
            metrics.reliability_rate = 0.0
            metrics.availability_rate = 0.0

        return metrics

    def calculate_daily_site(
        self,
        site_id: str,
        hourly_metrics: list[HourlyMetrics],
        date: datetime,
    ) -> dict:
        """
        Aggregate hourly metrics to daily site-level metrics.

        Args:
            site_id: Site identifier
            hourly_metrics: All hourly metrics for connectors at this site
            date: The date to aggregate

        Returns:
            Dictionary of daily metrics
        """
        if not hourly_metrics:
            return {
                "date": date.date(),
                "site_id": site_id,
                "total_connectors": 0,
                "active_connectors": 0,
                "avg_utilisation_rate": 0.0,
            }

        # Group by connector
        connectors: dict[str, list[HourlyMetrics]] = {}
        for m in hourly_metrics:
            if m.connector_id not in connectors:
                connectors[m.connector_id] = []
            connectors[m.connector_id].append(m)

        # Calculate per-connector daily metrics
        connector_utils = []
        connector_avails = []
        connector_reliabs = []
        active_connectors = 0

        for conn_id, conn_metrics in connectors.items():
            if not conn_metrics:
                continue

            # Daily average for this connector
            util = sum(m.utilisation_rate for m in conn_metrics) / len(conn_metrics)
            avail = sum(m.availability_rate for m in conn_metrics) / len(conn_metrics)
            reliab = sum(m.reliability_rate for m in conn_metrics) / len(conn_metrics)

            connector_utils.append(util)
            connector_avails.append(avail)
            connector_reliabs.append(reliab)

            if sum(m.sample_count for m in conn_metrics) > 0:
                active_connectors += 1

        # Find peak hour
        hourly_totals: dict[int, list[float]] = {}
        for m in hourly_metrics:
            hour = m.hour.hour
            if hour not in hourly_totals:
                hourly_totals[hour] = []
            hourly_totals[hour].append(m.utilisation_rate)

        peak_hour = None
        peak_util = 0.0
        for hour, utils in hourly_totals.items():
            avg = sum(utils) / len(utils)
            if avg > peak_util:
                peak_util = avg
                peak_hour = hour

        # Total sessions
        total_sessions = sum(m.session_count for m in hourly_metrics)

        return {
            "date": date.date(),
            "site_id": site_id,
            "total_connectors": len(connectors),
            "active_connectors": active_connectors,
            "avg_utilisation_rate": (
                sum(connector_utils) / len(connector_utils) if connector_utils else 0.0
            ),
            "min_utilisation_rate": min(connector_utils) if connector_utils else 0.0,
            "max_utilisation_rate": max(connector_utils) if connector_utils else 0.0,
            "avg_availability_rate": (
                sum(connector_avails) / len(connector_avails) if connector_avails else 0.0
            ),
            "avg_reliability_rate": (
                sum(connector_reliabs) / len(connector_reliabs) if connector_reliabs else 0.0
            ),
            "peak_hour": peak_hour,
            "peak_utilisation_rate": peak_util,
            "total_sessions": total_sessions,
            "data_completeness": (
                sum(m.data_completeness for m in hourly_metrics) / len(hourly_metrics)
                if hourly_metrics
                else 0.0
            ),
        }

    def detect_flapping(
        self,
        events: list[StatusEvent],
        window_minutes: int = 10,
        threshold: int = 5,
    ) -> list[tuple[datetime, datetime]]:
        """
        Detect periods of status flapping.

        Flapping is rapid oscillation between statuses, often indicating
        hardware issues or data quality problems.

        Args:
            events: Status events to analyse
            window_minutes: Window size to check for flapping
            threshold: Number of changes to consider flapping

        Returns:
            List of (start, end) tuples for flapping periods
        """
        if len(events) < threshold:
            return []

        events = sorted(events, key=lambda e: e.timestamp)
        flapping_periods = []

        window = timedelta(minutes=window_minutes)

        for i, event in enumerate(events):
            window_end = event.timestamp + window
            changes_in_window = sum(
                1 for e in events[i:] if e.timestamp < window_end
            )

            if changes_in_window >= threshold:
                # Find end of flapping period
                end_idx = i
                for j in range(i, len(events)):
                    if events[j].timestamp >= window_end:
                        break
                    end_idx = j

                flapping_periods.append((event.timestamp, events[end_idx].timestamp))

        # Merge overlapping periods
        merged = []
        for start, end in sorted(flapping_periods):
            if merged and start <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], end))
            else:
                merged.append((start, end))

        return merged

    def generate_hourly_series(
        self,
        start: datetime,
        end: datetime,
    ) -> Iterator[datetime]:
        """Generate hourly timestamps for a date range."""
        current = start.replace(minute=0, second=0, microsecond=0)
        while current < end:
            yield current
            current += timedelta(hours=1)
