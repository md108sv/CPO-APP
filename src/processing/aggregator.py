"""
Data aggregation service.

Computes aggregated metrics from raw status events:
- Hourly utilisation per connector
- Daily utilisation per site
- CPO-level metrics
- Reliability statistics
"""

from datetime import datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from config.settings import get_settings
from src.models import (
    Connector,
    DailyUtilisation,
    EVSE,
    HourlyUtilisation,
    Site,
    StatusEvent,
    StatusType,
)
from src.processing.utilisation import (
    HourlyMetrics,
    StatusCategory,
    StatusEvent as ProcessingStatusEvent,
    UtilisationCalculator,
)

logger = structlog.get_logger(__name__)


class DataAggregator:
    """
    Service for aggregating status events into utilisation metrics.

    Runs periodically to:
    1. Compute hourly metrics from status_events
    2. Aggregate hourly metrics to daily site metrics
    3. Calculate rolling reliability statistics
    """

    def __init__(self, db_url: str | None = None):
        """Initialize aggregator."""
        settings = get_settings()
        db_url = db_url or settings.database.async_url

        self.engine = create_async_engine(
            db_url,
            pool_size=5,
            max_overflow=10,
        )
        self.session_factory = sessionmaker(
            self.engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )
        self.calculator = UtilisationCalculator()

    async def aggregate_hourly(
        self,
        start_hour: datetime,
        end_hour: datetime | None = None,
    ) -> int:
        """
        Aggregate status events to hourly utilisation.

        Args:
            start_hour: Start of time range
            end_hour: End of time range (default: start_hour + 1 hour)

        Returns:
            Number of hourly records created/updated
        """
        if end_hour is None:
            end_hour = start_hour + timedelta(hours=1)

        async with self.session_factory() as session:
            # Get all connectors with events in this time range
            connectors_result = await session.execute(
                select(Connector.id)
                .join(StatusEvent, StatusEvent.connector_id == Connector.id)
                .where(StatusEvent.timestamp >= start_hour)
                .where(StatusEvent.timestamp < end_hour)
                .distinct()
            )
            connector_ids = [row[0] for row in connectors_result.fetchall()]

            records_created = 0

            for connector_id in connector_ids:
                try:
                    metrics = await self._calculate_hourly_for_connector(
                        session, connector_id, start_hour, end_hour
                    )

                    if metrics:
                        await self._upsert_hourly_metrics(session, metrics)
                        records_created += 1

                except Exception as e:
                    logger.error(
                        "Failed to aggregate hourly",
                        connector_id=connector_id,
                        hour=start_hour,
                        error=str(e),
                    )

            await session.commit()

        logger.info(
            "Hourly aggregation complete",
            start=start_hour,
            end=end_hour,
            records=records_created,
        )

        return records_created

    async def _calculate_hourly_for_connector(
        self,
        session: AsyncSession,
        connector_id: str,
        start_hour: datetime,
        end_hour: datetime,
    ) -> HourlyMetrics | None:
        """Calculate hourly metrics for a single connector."""
        # Fetch status events for the hour (with buffer for period calculation)
        buffer = timedelta(minutes=15)
        result = await session.execute(
            select(StatusEvent)
            .where(StatusEvent.connector_id == connector_id)
            .where(StatusEvent.timestamp >= start_hour - buffer)
            .where(StatusEvent.timestamp < end_hour + buffer)
            .order_by(StatusEvent.timestamp)
        )
        events_db = result.scalars().all()

        if not events_db:
            return None

        # Convert to processing format
        events = [
            ProcessingStatusEvent(
                timestamp=e.timestamp,
                connector_id=e.connector_id,
                status=e.status,
                raw_status=e.raw_status,
                is_interpolated=e.is_interpolated,
            )
            for e in events_db
        ]

        return self.calculator.calculate_hourly(
            connector_id=connector_id,
            events=events,
            hour_start=start_hour,
        )

    async def _upsert_hourly_metrics(
        self,
        session: AsyncSession,
        metrics: HourlyMetrics,
    ) -> None:
        """Insert or update hourly utilisation record."""
        # Check for existing record
        result = await session.execute(
            select(HourlyUtilisation)
            .where(HourlyUtilisation.hour == metrics.hour)
            .where(HourlyUtilisation.connector_id == metrics.connector_id)
        )
        existing = result.scalar_one_or_none()

        if existing:
            existing.time_available = metrics.time_available
            existing.time_occupied = metrics.time_occupied
            existing.time_out_of_service = metrics.time_out_of_service
            existing.time_offline = metrics.time_offline
            existing.time_reserved = metrics.time_reserved
            existing.utilisation_rate = metrics.utilisation_rate
            existing.availability_rate = metrics.availability_rate
            existing.reliability_rate = metrics.reliability_rate
            existing.session_count = metrics.session_count
            existing.avg_session_minutes = metrics.avg_session_minutes
            existing.sample_count = metrics.sample_count
            existing.data_completeness = metrics.data_completeness
            existing.has_gaps = metrics.has_gaps
        else:
            record = HourlyUtilisation(
                hour=metrics.hour,
                connector_id=metrics.connector_id,
                time_available=metrics.time_available,
                time_occupied=metrics.time_occupied,
                time_out_of_service=metrics.time_out_of_service,
                time_offline=metrics.time_offline,
                time_reserved=metrics.time_reserved,
                utilisation_rate=metrics.utilisation_rate,
                availability_rate=metrics.availability_rate,
                reliability_rate=metrics.reliability_rate,
                session_count=metrics.session_count,
                avg_session_minutes=metrics.avg_session_minutes,
                sample_count=metrics.sample_count,
                data_completeness=metrics.data_completeness,
                has_gaps=metrics.has_gaps,
            )
            session.add(record)

    async def aggregate_daily(self, date: datetime) -> int:
        """
        Aggregate hourly metrics to daily site-level metrics.

        Args:
            date: The date to aggregate

        Returns:
            Number of daily records created/updated
        """
        start_of_day = date.replace(hour=0, minute=0, second=0, microsecond=0)
        end_of_day = start_of_day + timedelta(days=1)

        async with self.session_factory() as session:
            # Get sites with hourly data for this day
            sites_result = await session.execute(
                select(Site.id)
                .join(EVSE, EVSE.site_id == Site.id)
                .join(Connector, Connector.evse_id == EVSE.id)
                .join(HourlyUtilisation, HourlyUtilisation.connector_id == Connector.id)
                .where(HourlyUtilisation.hour >= start_of_day)
                .where(HourlyUtilisation.hour < end_of_day)
                .distinct()
            )
            site_ids = [row[0] for row in sites_result.fetchall()]

            records_created = 0

            for site_id in site_ids:
                try:
                    await self._calculate_daily_for_site(
                        session, site_id, start_of_day
                    )
                    records_created += 1
                except Exception as e:
                    logger.error(
                        "Failed to aggregate daily",
                        site_id=site_id,
                        date=date,
                        error=str(e),
                    )

            await session.commit()

        logger.info(
            "Daily aggregation complete",
            date=date.date(),
            records=records_created,
        )

        return records_created

    async def _calculate_daily_for_site(
        self,
        session: AsyncSession,
        site_id: str,
        start_of_day: datetime,
    ) -> None:
        """Calculate daily metrics for a single site."""
        end_of_day = start_of_day + timedelta(days=1)

        # Get all hourly metrics for connectors at this site
        result = await session.execute(
            select(HourlyUtilisation)
            .join(Connector, Connector.id == HourlyUtilisation.connector_id)
            .join(EVSE, EVSE.id == Connector.evse_id)
            .where(EVSE.site_id == site_id)
            .where(HourlyUtilisation.hour >= start_of_day)
            .where(HourlyUtilisation.hour < end_of_day)
        )
        hourly_records = result.scalars().all()

        if not hourly_records:
            return

        # Calculate aggregates
        daily_metrics = self.calculator.calculate_daily_site(
            site_id=site_id,
            hourly_metrics=[
                HourlyMetrics(
                    hour=h.hour,
                    connector_id=h.connector_id,
                    time_available=h.time_available,
                    time_occupied=h.time_occupied,
                    time_out_of_service=h.time_out_of_service,
                    time_offline=h.time_offline,
                    time_reserved=h.time_reserved,
                    utilisation_rate=h.utilisation_rate,
                    availability_rate=h.availability_rate,
                    reliability_rate=h.reliability_rate,
                    session_count=h.session_count,
                    sample_count=h.sample_count,
                    data_completeness=h.data_completeness,
                    has_gaps=h.has_gaps,
                )
                for h in hourly_records
            ],
            date=start_of_day,
        )

        # Upsert daily record
        existing_result = await session.execute(
            select(DailyUtilisation)
            .where(DailyUtilisation.date == start_of_day.date())
            .where(DailyUtilisation.site_id == site_id)
        )
        existing = existing_result.scalar_one_or_none()

        if existing:
            for key, value in daily_metrics.items():
                if key not in ("date", "site_id"):
                    setattr(existing, key, value)
        else:
            record = DailyUtilisation(
                date=daily_metrics["date"],
                site_id=daily_metrics["site_id"],
                total_connectors=daily_metrics["total_connectors"],
                active_connectors=daily_metrics["active_connectors"],
                avg_utilisation_rate=daily_metrics["avg_utilisation_rate"],
                min_utilisation_rate=daily_metrics["min_utilisation_rate"],
                max_utilisation_rate=daily_metrics["max_utilisation_rate"],
                avg_availability_rate=daily_metrics["avg_availability_rate"],
                avg_reliability_rate=daily_metrics["avg_reliability_rate"],
                peak_hour=daily_metrics["peak_hour"],
                peak_utilisation_rate=daily_metrics["peak_utilisation_rate"],
                total_sessions=daily_metrics["total_sessions"],
                data_completeness=daily_metrics["data_completeness"],
            )
            session.add(record)

    async def backfill(
        self,
        start_date: datetime,
        end_date: datetime,
    ) -> dict[str, int]:
        """
        Backfill aggregations for a date range.

        Useful for reprocessing historical data.

        Args:
            start_date: Start of range
            end_date: End of range

        Returns:
            Summary of records processed
        """
        hourly_count = 0
        daily_count = 0

        current_hour = start_date.replace(minute=0, second=0, microsecond=0)

        # Process hourly
        while current_hour < end_date:
            hourly_count += await self.aggregate_hourly(current_hour)
            current_hour += timedelta(hours=1)

        # Process daily
        current_date = start_date.replace(hour=0, minute=0, second=0, microsecond=0)
        while current_date < end_date:
            daily_count += await self.aggregate_daily(current_date)
            current_date += timedelta(days=1)

        return {
            "hourly_records": hourly_count,
            "daily_records": daily_count,
        }

    async def close(self) -> None:
        """Close database connections."""
        await self.engine.dispose()
