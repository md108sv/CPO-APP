"""Tests for utilisation calculation."""

from datetime import datetime, timedelta

import pytest

from src.connectors.schemas import StatusEnum
from src.processing.utilisation import (
    HourlyMetrics,
    StatusCategory,
    StatusPeriod,
    UtilisationCalculator,
    StatusEvent,
)


@pytest.fixture
def calculator():
    """Create utilisation calculator."""
    return UtilisationCalculator()


class TestStatusPeriod:
    """Tests for StatusPeriod dataclass."""

    def test_duration_calculation(self):
        """Test duration is calculated correctly."""
        start = datetime(2024, 1, 1, 10, 0, 0)
        end = datetime(2024, 1, 1, 10, 30, 0)
        period = StatusPeriod(
            status=StatusCategory.AVAILABLE,
            start=start,
            end=end,
        )
        assert period.duration_seconds == 1800  # 30 minutes


class TestUtilisationCalculator:
    """Tests for UtilisationCalculator."""

    def test_events_to_periods_empty(self, calculator):
        """Empty events list returns empty periods."""
        result = calculator.events_to_periods([])
        assert result == []

    def test_events_to_periods_single_event(self, calculator):
        """Single event with no end time returns empty (too short)."""
        event = StatusEvent(
            timestamp=datetime(2024, 1, 1, 10, 0, 0),
            connector_id="test-1",
            status=StatusEnum.AVAILABLE,
        )
        # With only one event and same end time, duration is 0
        result = calculator.events_to_periods([event])
        assert len(result) == 0  # Filtered due to min duration

    def test_events_to_periods_multiple_events(self, calculator):
        """Multiple events create periods between them."""
        events = [
            StatusEvent(
                timestamp=datetime(2024, 1, 1, 10, 0, 0),
                connector_id="test-1",
                status=StatusEnum.AVAILABLE,
            ),
            StatusEvent(
                timestamp=datetime(2024, 1, 1, 10, 30, 0),
                connector_id="test-1",
                status=StatusEnum.OCCUPIED,
            ),
            StatusEvent(
                timestamp=datetime(2024, 1, 1, 11, 0, 0),
                connector_id="test-1",
                status=StatusEnum.AVAILABLE,
            ),
        ]
        result = calculator.events_to_periods(
            events,
            period_end=datetime(2024, 1, 1, 11, 30, 0),
        )

        assert len(result) == 3
        assert result[0].status == StatusCategory.AVAILABLE
        assert result[0].duration_seconds == 1800  # 30 min
        assert result[1].status == StatusCategory.OCCUPIED
        assert result[1].duration_seconds == 1800  # 30 min

    def test_gap_detection(self, calculator):
        """Large gaps are marked as interpolated."""
        events = [
            StatusEvent(
                timestamp=datetime(2024, 1, 1, 10, 0, 0),
                connector_id="test-1",
                status=StatusEnum.AVAILABLE,
            ),
            StatusEvent(
                timestamp=datetime(2024, 1, 1, 12, 0, 0),  # 2 hour gap
                connector_id="test-1",
                status=StatusEnum.OCCUPIED,
            ),
        ]
        result = calculator.events_to_periods(events)

        # First period should be capped at max_gap and marked interpolated
        assert result[0].is_interpolated

    def test_calculate_hourly_all_available(self, calculator):
        """Hour with all available status."""
        hour = datetime(2024, 1, 1, 10, 0, 0)
        events = [
            StatusEvent(
                timestamp=hour,
                connector_id="test-1",
                status=StatusEnum.AVAILABLE,
            ),
        ]

        result = calculator.calculate_hourly("test-1", events, hour)

        assert result.time_available > 0
        assert result.time_occupied == 0
        assert result.utilisation_rate == 0.0
        assert result.availability_rate > 0

    def test_calculate_hourly_all_occupied(self, calculator):
        """Hour with all occupied status."""
        hour = datetime(2024, 1, 1, 10, 0, 0)
        events = [
            StatusEvent(
                timestamp=hour,
                connector_id="test-1",
                status=StatusEnum.OCCUPIED,
            ),
        ]

        result = calculator.calculate_hourly("test-1", events, hour)

        assert result.time_occupied > 0
        assert result.utilisation_rate == 1.0  # 100% utilised

    def test_calculate_hourly_mixed_status(self, calculator):
        """Hour with mixed available/occupied."""
        hour = datetime(2024, 1, 1, 10, 0, 0)
        events = [
            StatusEvent(
                timestamp=datetime(2024, 1, 1, 10, 0, 0),
                connector_id="test-1",
                status=StatusEnum.AVAILABLE,
            ),
            StatusEvent(
                timestamp=datetime(2024, 1, 1, 10, 30, 0),
                connector_id="test-1",
                status=StatusEnum.OCCUPIED,
            ),
        ]

        result = calculator.calculate_hourly("test-1", events, hour)

        assert result.time_available > 0
        assert result.time_occupied > 0
        # 50% utilisation (30 min available, 30 min occupied)
        assert 0.4 < result.utilisation_rate < 0.6

    def test_calculate_hourly_out_of_service(self, calculator):
        """Hour with out of service status."""
        hour = datetime(2024, 1, 1, 10, 0, 0)
        events = [
            StatusEvent(
                timestamp=hour,
                connector_id="test-1",
                status=StatusEnum.OUT_OF_SERVICE,
            ),
        ]

        result = calculator.calculate_hourly("test-1", events, hour)

        assert result.time_out_of_service > 0
        assert result.reliability_rate < 1.0
        assert result.availability_rate == 0.0

    def test_calculate_hourly_no_events(self, calculator):
        """Hour with no events marks as offline."""
        hour = datetime(2024, 1, 1, 10, 0, 0)
        events = []

        result = calculator.calculate_hourly("test-1", events, hour)

        assert result.time_offline == 3600
        assert result.has_gaps
        assert result.reliability_rate == 0.0

    def test_session_counting(self, calculator):
        """Sessions are counted from transitions to occupied."""
        hour = datetime(2024, 1, 1, 10, 0, 0)
        events = [
            StatusEvent(
                timestamp=datetime(2024, 1, 1, 10, 0, 0),
                connector_id="test-1",
                status=StatusEnum.AVAILABLE,
            ),
            StatusEvent(
                timestamp=datetime(2024, 1, 1, 10, 15, 0),
                connector_id="test-1",
                status=StatusEnum.OCCUPIED,
            ),
            StatusEvent(
                timestamp=datetime(2024, 1, 1, 10, 30, 0),
                connector_id="test-1",
                status=StatusEnum.AVAILABLE,
            ),
            StatusEvent(
                timestamp=datetime(2024, 1, 1, 10, 45, 0),
                connector_id="test-1",
                status=StatusEnum.OCCUPIED,
            ),
        ]

        result = calculator.calculate_hourly("test-1", events, hour)

        assert result.session_count == 2

    def test_detect_flapping(self, calculator):
        """Detect rapid status changes."""
        events = [
            StatusEvent(
                timestamp=datetime(2024, 1, 1, 10, 0, 0),
                connector_id="test-1",
                status=StatusEnum.AVAILABLE,
            ),
            StatusEvent(
                timestamp=datetime(2024, 1, 1, 10, 1, 0),
                connector_id="test-1",
                status=StatusEnum.OCCUPIED,
            ),
            StatusEvent(
                timestamp=datetime(2024, 1, 1, 10, 2, 0),
                connector_id="test-1",
                status=StatusEnum.AVAILABLE,
            ),
            StatusEvent(
                timestamp=datetime(2024, 1, 1, 10, 3, 0),
                connector_id="test-1",
                status=StatusEnum.OCCUPIED,
            ),
            StatusEvent(
                timestamp=datetime(2024, 1, 1, 10, 4, 0),
                connector_id="test-1",
                status=StatusEnum.AVAILABLE,
            ),
            StatusEvent(
                timestamp=datetime(2024, 1, 1, 10, 5, 0),
                connector_id="test-1",
                status=StatusEnum.OCCUPIED,
            ),
        ]

        flapping_periods = calculator.detect_flapping(events, window_minutes=10, threshold=5)

        assert len(flapping_periods) > 0

    def test_generate_hourly_series(self, calculator):
        """Generate hourly timestamps for a range."""
        start = datetime(2024, 1, 1, 0, 0, 0)
        end = datetime(2024, 1, 1, 3, 0, 0)

        hours = list(calculator.generate_hourly_series(start, end))

        assert len(hours) == 3
        assert hours[0] == datetime(2024, 1, 1, 0, 0, 0)
        assert hours[1] == datetime(2024, 1, 1, 1, 0, 0)
        assert hours[2] == datetime(2024, 1, 1, 2, 0, 0)
