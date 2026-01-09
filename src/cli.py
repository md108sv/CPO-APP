"""
Command-line interface for CPO Analytics.

Provides commands for:
- Running data ingestion
- Aggregating metrics
- Launching dashboard
- Database management
"""

import asyncio
import sys
from datetime import datetime, timedelta

import click
import structlog
from rich.console import Console
from rich.table import Table

from config.settings import get_settings


console = Console()
logger = structlog.get_logger(__name__)


def setup_logging(debug: bool = False):
    """Configure structured logging."""
    import logging

    log_level = logging.DEBUG if debug else logging.INFO

    structlog.configure(
        processors=[
            structlog.stdlib.filter_by_level,
            structlog.stdlib.add_logger_name,
            structlog.stdlib.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.UnicodeDecoder(),
            structlog.dev.ConsoleRenderer() if debug else structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.stdlib.BoundLogger,
        context_class=dict,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )

    logging.basicConfig(
        format="%(message)s",
        level=log_level,
        stream=sys.stdout,
    )


@click.group()
@click.option("--debug/--no-debug", default=False, help="Enable debug logging")
@click.pass_context
def cli(ctx, debug):
    """CPO Analytics Platform CLI."""
    ctx.ensure_object(dict)
    ctx.obj["debug"] = debug
    setup_logging(debug)


@cli.command()
@click.option("--cpo", "-c", help="Specific CPO slug to poll (default: all)")
@click.option("--once/--continuous", default=True, help="Run once or continuously")
@click.option("--interval", "-i", default=300, help="Poll interval in seconds")
@click.pass_context
def ingest(ctx, cpo, once, interval):
    """Run data ingestion from CPO connectors."""
    from src.processing.ingestion import DataIngestionService

    async def run_ingestion():
        service = DataIngestionService()
        await service.initialize()

        try:
            if once:
                if cpo:
                    console.print(f"[blue]Polling {cpo}...[/blue]")
                    result = await service.poll_single(cpo)
                    _print_result(cpo, result)
                else:
                    console.print("[blue]Polling all CPOs...[/blue]")
                    results = await service.poll_all()
                    for slug, result in results.items():
                        _print_result(slug, result)
            else:
                console.print(f"[blue]Starting continuous polling (interval: {interval}s)[/blue]")
                while True:
                    results = await service.poll_all()
                    for slug, result in results.items():
                        _print_result(slug, result)
                    await asyncio.sleep(interval)
        finally:
            await service.close()

    asyncio.run(run_ingestion())


def _print_result(cpo: str, result):
    """Print fetch result summary."""
    from src.connectors.schemas import FetchResult

    if result.success:
        console.print(
            f"[green]OK[/green] {cpo}: "
            f"{len(result.sites)} sites, "
            f"{result.total_connectors} connectors, "
            f"{result.ultra_rapid_count} ultra-rapid"
        )
    else:
        console.print(f"[red]FAIL[/red] {cpo}: {result.error}")


@cli.command()
@click.option("--hours", "-h", default=24, help="Hours to process")
@click.option("--start", "-s", help="Start datetime (ISO format)")
@click.pass_context
def aggregate(ctx, hours, start):
    """Run metric aggregation."""
    from src.processing.aggregator import DataAggregator

    async def run_aggregation():
        aggregator = DataAggregator()

        try:
            if start:
                start_dt = datetime.fromisoformat(start)
            else:
                start_dt = datetime.utcnow() - timedelta(hours=hours)

            end_dt = datetime.utcnow()

            console.print(f"[blue]Aggregating from {start_dt} to {end_dt}[/blue]")

            results = await aggregator.backfill(start_dt, end_dt)

            console.print(
                f"[green]Complete[/green]: "
                f"{results['hourly_records']} hourly, "
                f"{results['daily_records']} daily records"
            )
        finally:
            await aggregator.close()

    asyncio.run(run_aggregation())


@cli.command()
@click.option("--host", "-h", default="0.0.0.0", help="Dashboard host")
@click.option("--port", "-p", default=8501, help="Dashboard port")
@click.pass_context
def dashboard(ctx, host, port):
    """Launch the Streamlit dashboard."""
    import subprocess

    console.print(f"[blue]Launching dashboard at http://{host}:{port}[/blue]")

    subprocess.run([
        "streamlit", "run",
        "src/dashboard/app.py",
        "--server.address", host,
        "--server.port", str(port),
        "--server.headless", "true",
    ])


@cli.command()
@click.pass_context
def list_connectors(ctx):
    """List available CPO connectors."""
    from src.connectors.base import ConnectorRegistry

    # Import all connectors to register them
    from src.connectors import gridserve, ionity, bp_pulse, instavolt, tesla, ncr, ocpi  # noqa

    table = Table(title="Registered CPO Connectors")
    table.add_column("Slug", style="cyan")
    table.add_column("Name", style="green")
    table.add_column("Class", style="yellow")

    for slug, connector_cls in ConnectorRegistry.get_all().items():
        table.add_row(slug, connector_cls.cpo_name, connector_cls.__name__)

    console.print(table)


@cli.command()
@click.option("--revision", "-r", default="head", help="Target revision")
@click.pass_context
def db_upgrade(ctx, revision):
    """Run database migrations."""
    from alembic import command
    from alembic.config import Config

    alembic_cfg = Config("alembic.ini")
    console.print(f"[blue]Running migrations to {revision}[/blue]")
    command.upgrade(alembic_cfg, revision)
    console.print("[green]Migrations complete[/green]")


@cli.command()
@click.pass_context
def db_downgrade(ctx):
    """Rollback last migration."""
    from alembic import command
    from alembic.config import Config

    alembic_cfg = Config("alembic.ini")
    console.print("[yellow]Rolling back one migration[/yellow]")
    command.downgrade(alembic_cfg, "-1")
    console.print("[green]Rollback complete[/green]")


@cli.command()
@click.pass_context
def status(ctx):
    """Show system status."""
    settings = get_settings()

    table = Table(title="CPO Analytics Status")
    table.add_column("Component", style="cyan")
    table.add_column("Status", style="green")
    table.add_column("Details")

    # Database status
    try:
        from sqlalchemy import create_engine, text

        engine = create_engine(settings.database.sync_url)
        with engine.connect() as conn:
            result = conn.execute(text("SELECT version()"))
            version = result.scalar()
        table.add_row("Database", "[green]OK[/green]", f"PostgreSQL {version[:20]}...")
    except Exception as e:
        table.add_row("Database", "[red]ERROR[/red]", str(e)[:50])

    # Redis status
    try:
        import redis

        r = redis.from_url(settings.redis.url)
        r.ping()
        table.add_row("Redis", "[green]OK[/green]", settings.redis.url)
    except Exception as e:
        table.add_row("Redis", "[yellow]N/A[/yellow]", str(e)[:50])

    # Connectors
    from src.connectors.base import ConnectorRegistry
    from src.connectors import gridserve, ionity, bp_pulse, instavolt, tesla, ncr, ocpi  # noqa

    connector_count = len(ConnectorRegistry.get_all())
    table.add_row("Connectors", "[green]OK[/green]", f"{connector_count} registered")

    console.print(table)


def main():
    """Main entry point."""
    cli(obj={})


if __name__ == "__main__":
    main()
