"""
Data ingestion service.

Orchestrates the polling of CPO connectors and storage of data.
"""

import asyncio
from datetime import datetime
from typing import Any
from uuid import uuid4

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from config.settings import get_settings
from src.connectors.base import BaseConnector, ConnectorRegistry
from src.connectors.schemas import FetchResult, SiteData, StatusData
from src.models import (
    CPO,
    Connector,
    ConnectorStatus,
    EVSE,
    Site,
    StatusEvent,
    StatusType,
)

logger = structlog.get_logger(__name__)


class DataIngestionService:
    """
    Service for ingesting charger data from CPO connectors.

    Responsibilities:
    - Poll configured CPO connectors on schedule
    - Upsert site/EVSE/connector data
    - Record status events in time-series
    - Store raw responses for debugging
    """

    def __init__(self, db_url: str | None = None):
        """
        Initialize ingestion service.

        Args:
            db_url: Database URL (uses settings if not provided)
        """
        settings = get_settings()
        db_url = db_url or settings.database.async_url

        self.engine = create_async_engine(
            db_url,
            pool_size=settings.database.pool_size,
            max_overflow=settings.database.max_overflow,
        )
        self.session_factory = sessionmaker(
            self.engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )

        self.connectors: dict[str, BaseConnector] = {}
        self._running = False

    async def initialize(self) -> None:
        """Initialize the service and load connector configurations."""
        async with self.session_factory() as session:
            # Load active CPOs from database
            result = await session.execute(
                select(CPO).where(CPO.is_active == True)  # noqa: E712
            )
            cpos = result.scalars().all()

            for cpo in cpos:
                try:
                    connector = ConnectorRegistry.create(
                        cpo.slug,
                        config=cpo.connector_config,
                    )
                    self.connectors[cpo.slug] = connector
                    logger.info("Loaded connector", cpo=cpo.slug)
                except ValueError:
                    logger.warning("No connector registered", cpo=cpo.slug)

    async def poll_all(self) -> dict[str, FetchResult]:
        """
        Poll all configured connectors.

        Returns:
            Dictionary mapping CPO slug to fetch result
        """
        results = {}

        # Run polls concurrently
        tasks = [
            self._poll_connector(slug, connector)
            for slug, connector in self.connectors.items()
        ]

        completed = await asyncio.gather(*tasks, return_exceptions=True)

        for slug, result in zip(self.connectors.keys(), completed):
            if isinstance(result, Exception):
                logger.error("Poll failed", cpo=slug, error=str(result))
                results[slug] = FetchResult(
                    cpo_slug=slug,
                    success=False,
                    error=str(result),
                )
            else:
                results[slug] = result

        return results

    async def _poll_connector(
        self,
        slug: str,
        connector: BaseConnector,
    ) -> FetchResult:
        """Poll a single connector and process results."""
        try:
            async with connector:
                result = await connector.fetch_all()

            if result.success:
                await self._process_result(result)

            return result

        except Exception as e:
            logger.error("Connector poll failed", cpo=slug, error=str(e))
            return FetchResult(
                cpo_slug=slug,
                success=False,
                error=str(e),
            )

    async def _process_result(self, result: FetchResult) -> None:
        """Process a successful fetch result."""
        async with self.session_factory() as session:
            async with session.begin():
                # Get or create CPO
                cpo = await self._get_or_create_cpo(session, result.cpo_slug)

                # Process sites
                for site_data in result.sites:
                    await self._upsert_site(session, cpo, site_data)

                # Update CPO last poll time
                cpo.last_successful_poll = datetime.utcnow()

            await session.commit()

        logger.info(
            "Processed fetch result",
            cpo=result.cpo_slug,
            sites=len(result.sites),
            status_updates=len(result.status_updates),
        )

    async def _get_or_create_cpo(
        self,
        session: AsyncSession,
        slug: str,
    ) -> CPO:
        """Get or create CPO record."""
        result = await session.execute(select(CPO).where(CPO.slug == slug))
        cpo = result.scalar_one_or_none()

        if not cpo:
            connector_cls = ConnectorRegistry.get(slug)
            cpo = CPO(
                id=str(uuid4()),
                name=connector_cls.cpo_name if connector_cls else slug,
                slug=slug,
                connector_class=connector_cls.__name__ if connector_cls else None,
                is_active=True,
            )
            session.add(cpo)

        return cpo

    async def _upsert_site(
        self,
        session: AsyncSession,
        cpo: CPO,
        site_data: SiteData,
    ) -> Site:
        """Upsert site and its EVSEs/connectors."""
        # Check for existing site
        result = await session.execute(
            select(Site).where(
                Site.cpo_id == cpo.id,
                Site.external_id == site_data.external_id,
            )
        )
        site = result.scalar_one_or_none()

        if site:
            # Update existing site
            site.name = site_data.name
            site.address = site_data.address
            site.postcode = site_data.postcode
            site.city = site_data.city
            site.latitude = site_data.latitude
            site.longitude = site_data.longitude
            site.site_type = site_data.site_type
            site.is_24_hours = site_data.is_24_hours
            site.metadata = site_data.metadata
        else:
            # Create new site
            site = Site(
                id=str(uuid4()),
                cpo_id=cpo.id,
                name=site_data.name,
                external_id=site_data.external_id,
                address=site_data.address,
                postcode=site_data.postcode,
                city=site_data.city,
                latitude=site_data.latitude,
                longitude=site_data.longitude,
                site_type=site_data.site_type,
                is_24_hours=site_data.is_24_hours,
                metadata=site_data.metadata,
            )
            session.add(site)

        # Process EVSEs
        for evse_data in site_data.evses:
            await self._upsert_evse(session, site, evse_data)

        return site

    async def _upsert_evse(
        self,
        session: AsyncSession,
        site: Site,
        evse_data: Any,
    ) -> EVSE:
        """Upsert EVSE and its connectors."""
        from src.models import PowerLevel

        # Check for existing EVSE
        result = await session.execute(
            select(EVSE).where(
                EVSE.site_id == site.id,
                EVSE.external_id == evse_data.external_id,
            )
        )
        evse = result.scalar_one_or_none()

        # Map power level
        power_level_map = {
            "slow": PowerLevel.SLOW,
            "fast": PowerLevel.FAST,
            "rapid": PowerLevel.RAPID,
            "ultra_rapid": PowerLevel.ULTRA_RAPID,
        }
        power_level = power_level_map.get(
            evse_data.power_level.value if evse_data.power_level else "ultra_rapid",
            PowerLevel.ULTRA_RAPID,
        )

        if evse:
            evse.max_power_kw = evse_data.max_power_kw
            evse.power_level = power_level
            evse.manufacturer = evse_data.manufacturer
            evse.model = evse_data.model
            evse.metadata = evse_data.metadata
        else:
            evse = EVSE(
                id=str(uuid4()),
                site_id=site.id,
                evse_id=evse_data.evse_id,
                external_id=evse_data.external_id,
                serial_number=evse_data.serial_number,
                max_power_kw=evse_data.max_power_kw,
                power_level=power_level,
                manufacturer=evse_data.manufacturer,
                model=evse_data.model,
                metadata=evse_data.metadata,
                is_active=True,
            )
            session.add(evse)

        # Process connectors
        for conn_data in evse_data.connectors:
            await self._upsert_connector(session, evse, conn_data)

        return evse

    async def _upsert_connector(
        self,
        session: AsyncSession,
        evse: EVSE,
        conn_data: Any,
    ) -> Connector:
        """Upsert connector and record status event."""
        from src.models import ConnectorType

        # Check for existing connector
        result = await session.execute(
            select(Connector).where(
                Connector.evse_id == evse.id,
                Connector.connector_id == conn_data.connector_id,
            )
        )
        connector = result.scalar_one_or_none()

        # Map connector type
        type_map = {
            "CCS": ConnectorType.CCS,
            "CHAdeMO": ConnectorType.CHADEMO,
            "Type2": ConnectorType.TYPE2,
            "Tesla": ConnectorType.TESLA,
            "GB/T": ConnectorType.GB_T,
            "Unknown": ConnectorType.UNKNOWN,
        }
        conn_type = type_map.get(
            conn_data.connector_type.value if conn_data.connector_type else "Unknown",
            ConnectorType.UNKNOWN,
        )

        # Map status
        status = self._map_status(conn_data.status) if conn_data.status else StatusType.UNKNOWN

        now = datetime.utcnow()

        if connector:
            # Track previous status for transition detection
            previous_status = connector.current_status

            connector.connector_type = conn_type
            connector.max_power_kw = conn_data.max_power_kw
            connector.current_status = status
            connector.status_updated_at = now
        else:
            previous_status = None
            connector = Connector(
                id=str(uuid4()),
                evse_id=evse.id,
                connector_id=conn_data.connector_id,
                external_id=conn_data.external_id,
                connector_type=conn_type,
                max_power_kw=conn_data.max_power_kw,
                max_voltage=conn_data.max_voltage,
                max_amperage=conn_data.max_amperage,
                current_status=status,
                status_updated_at=now,
            )
            session.add(connector)
            await session.flush()

        # Record status event
        status_event = StatusEvent(
            timestamp=now,
            connector_id=connector.id,
            status=status,
            previous_status=previous_status,
            raw_status=conn_data.status.raw_status if conn_data.status else None,
            source=evse.site.cpo.slug if hasattr(evse, "site") else None,
            is_interpolated=False,
        )
        session.add(status_event)

        return connector

    def _map_status(self, status_data: StatusData) -> StatusType:
        """Map StatusData to StatusType enum."""
        status_map = {
            "available": StatusType.AVAILABLE,
            "occupied": StatusType.OCCUPIED,
            "charging": StatusType.CHARGING,
            "reserved": StatusType.RESERVED,
            "out_of_service": StatusType.OUT_OF_SERVICE,
            "offline": StatusType.OFFLINE,
            "unknown": StatusType.UNKNOWN,
            "inoperative": StatusType.INOPERATIVE,
        }
        return status_map.get(status_data.status.value, StatusType.UNKNOWN)

    async def poll_single(self, cpo_slug: str) -> FetchResult:
        """Poll a single CPO."""
        if cpo_slug not in self.connectors:
            return FetchResult(
                cpo_slug=cpo_slug,
                success=False,
                error=f"No connector configured for {cpo_slug}",
            )

        return await self._poll_connector(cpo_slug, self.connectors[cpo_slug])

    async def close(self) -> None:
        """Close database connections."""
        await self.engine.dispose()
