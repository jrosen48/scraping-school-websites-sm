#!/usr/bin/env python3
"""
NCES School Social Media Scraper

A robust scraper to extract social media links from school websites.
All links are traceable back to NCES school IDs.

Usage:
    python main.py download --source api --year 2022
    python main.py scrape --states TN,CA --limit 1000
    python main.py export --format csv
    python main.py status
"""

import logging
import sys
from pathlib import Path
from typing import Optional, List

import click
from rich.console import Console
from rich.table import Table
from rich.progress import Progress, SpinnerColumn, BarColumn, TextColumn, TimeElapsedColumn
from rich.logging import RichHandler

# Add src to path
sys.path.insert(0, str(Path(__file__).parent))

from src.config import DATA_DIR, CHECKPOINTS_DIR, LOGS_DIR
from src.database import ScraperDatabase
from src.nces_downloader import NCESDownloader
from src.scraper import SchoolWebsiteScraper, run_scraper_sync
import asyncio

console = Console()

# Setup logging
def setup_logging(verbose: bool = False):
    """Configure logging with Rich handler."""
    LOGS_DIR.mkdir(parents=True, exist_ok=True)

    level = logging.DEBUG if verbose else logging.INFO

    # Console handler with Rich
    console_handler = RichHandler(
        console=console,
        show_time=True,
        show_path=False,
    )
    console_handler.setLevel(level)

    # File handler
    file_handler = logging.FileHandler(
        LOGS_DIR / "scraper.log",
        mode="a",
        encoding="utf-8",
    )
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(logging.Formatter(
        "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    ))

    # Configure root logger
    logging.basicConfig(
        level=logging.DEBUG,
        handlers=[console_handler, file_handler],
    )

    # Reduce noise from third-party libraries
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    logging.getLogger("aiohttp").setLevel(logging.WARNING)


@click.group()
@click.option("--verbose", "-v", is_flag=True, help="Enable verbose logging")
def cli(verbose: bool):
    """NCES School Social Media Scraper"""
    setup_logging(verbose)


@cli.command()
@click.option("--source", type=click.Choice(["api", "nces", "file"]), default="api",
              help="Data source: 'api' (Urban Institute), 'nces' (direct download), 'file' (local file)")
@click.option("--year", type=int, default=2022, help="School year (e.g., 2022 for 2022-23)")
@click.option("--states", type=str, default=None,
              help="Comma-separated state abbreviations (e.g., 'TN,CA,NY')")
@click.option("--file", "file_path", type=click.Path(exists=True), default=None,
              help="Path to existing NCES file (for source=file)")
@click.option("--add-websites-from", type=click.Path(exists=True), default=None,
              help="Path to file with website URLs to merge (must have ncessch column)")
def download(source: str, year: int, states: Optional[str], file_path: Optional[str],
             add_websites_from: Optional[str]):
    """Download and load NCES school data."""
    console.print("[bold blue]Downloading NCES School Data[/bold blue]")

    state_list = [s.strip().upper() for s in states.split(",")] if states else None

    downloader = NCESDownloader()
    db = ScraperDatabase()

    with console.status("[bold green]Fetching school data..."):
        try:
            if source == "file":
                if not file_path:
                    console.print("[red]Error: --file is required when source=file[/red]")
                    return
                df = downloader.load_from_existing_nces_file(Path(file_path))
                if state_list:
                    df = df[df["state"].isin(state_list)]
            else:
                df = downloader.get_schools_dataframe(
                    source=source,
                    year=year,
                    states=state_list,
                    existing_file=Path(file_path) if file_path else None,
                )

            # Merge website URLs from external file if provided
            if add_websites_from:
                import pandas as pd
                websites_df = pd.read_csv(add_websites_from)
                if "ncessch" in websites_df.columns and "website_url" in websites_df.columns:
                    websites_df["ncessch"] = websites_df["ncessch"].astype(str)
                    df["ncessch"] = df["ncessch"].astype(str)

                    # Update website URLs
                    website_map = dict(zip(websites_df["ncessch"], websites_df["website_url"]))
                    df["website_url"] = df.apply(
                        lambda row: website_map.get(row["ncessch"], row.get("website_url")),
                        axis=1
                    )
                    console.print(f"[green]Merged website URLs from {add_websites_from}[/green]")

            console.print(f"[green]Loaded {len(df)} schools[/green]")

        except Exception as e:
            console.print(f"[red]Error loading data: {e}[/red]")
            raise

    # Show statistics
    table = Table(title="School Data Summary")
    table.add_column("Metric", style="cyan")
    table.add_column("Value", style="green")

    table.add_row("Total Schools", str(len(df)))

    if "state" in df.columns:
        table.add_row("States", str(df["state"].nunique()))

    if "website_url" in df.columns:
        has_website = df["website_url"].notna().sum()
        table.add_row("With Website URL", f"{has_website} ({100*has_website/len(df):.1f}%)")

    if "school_level" in df.columns:
        for level in df["school_level"].dropna().unique()[:5]:
            count = (df["school_level"] == level).sum()
            table.add_row(f"  {level}", str(count))

    console.print(table)

    # Insert into database
    with console.status("[bold green]Saving to database..."):
        schools = df.to_dict("records")
        inserted = db.insert_schools(schools)
        console.print(f"[green]Inserted {inserted} schools into database[/green]")

    # Save to file
    output_path = downloader.save_schools_dataframe(df, f"schools_{year}")
    console.print(f"[green]Saved to {output_path}[/green]")


@cli.command()
@click.option("--states", type=str, default=None,
              help="Comma-separated state abbreviations to scrape (e.g., 'TN,CA')")
@click.option("--limit", type=int, default=None,
              help="Maximum number of schools to scrape")
@click.option("--batch-size", type=int, default=100,
              help="Number of schools to process per batch")
@click.option("--rate", type=float, default=5.0,
              help="Requests per second rate limit")
@click.option("--concurrent", type=int, default=10,
              help="Maximum concurrent requests")
def scrape(states: Optional[str], limit: Optional[int], batch_size: int,
           rate: float, concurrent: int):
    """Scrape school websites for social media links."""
    console.print("[bold blue]Starting School Website Scraper[/bold blue]")

    state_list = [s.strip().upper() for s in states.split(",")] if states else None

    db = ScraperDatabase()

    # Check if we have schools to scrape
    status_counts = db.get_school_count_by_status()
    total_pending = status_counts.get("pending", 0) + status_counts.get("failed", 0)

    if total_pending == 0:
        console.print("[yellow]No schools to scrape. Run 'download' first.[/yellow]")
        return

    console.print(f"[cyan]Schools pending: {total_pending}[/cyan]")

    # Configure scraper
    config = {
        "requests_per_second": rate,
        "concurrent_requests": concurrent,
    }

    scraper = SchoolWebsiteScraper(db=db, config=config)

    # Run with progress display
    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TextColumn("[progress.percentage]{task.percentage:>3.0f}%"),
        TimeElapsedColumn(),
        console=console,
    ) as progress:

        task = progress.add_task("Scraping...", total=limit or total_pending)

        def update_progress(stats):
            progress.update(task, completed=stats["processed"])

        try:
            summary = asyncio.run(scraper.run(
                states=state_list,
                limit=limit,
                batch_size=batch_size,
                progress_callback=update_progress,
            ))
        except KeyboardInterrupt:
            console.print("\n[yellow]Scraping interrupted. Progress saved.[/yellow]")
            summary = scraper._get_summary()

    # Display results
    _display_summary(summary)


@cli.command()
def status():
    """Show current scraping status and statistics."""
    db = ScraperDatabase()

    # Status counts
    status_counts = db.get_school_count_by_status()

    table = Table(title="Scraping Status")
    table.add_column("Status", style="cyan")
    table.add_column("Count", style="green")
    table.add_column("Percentage", style="yellow")

    total = sum(status_counts.values())
    for status, count in sorted(status_counts.items()):
        pct = 100 * count / total if total > 0 else 0
        table.add_row(status, str(count), f"{pct:.1f}%")

    table.add_row("─" * 15, "─" * 8, "─" * 10)
    table.add_row("Total", str(total), "100%")

    console.print(table)

    # Social media summary
    social_summary = db.get_social_media_summary()
    if social_summary:
        table2 = Table(title="Social Media Links Found")
        table2.add_column("Platform", style="cyan")
        table2.add_column("Schools", style="green")
        table2.add_column("Links", style="yellow")

        for platform, data in sorted(social_summary.items(), key=lambda x: -x[1]["schools"]):
            table2.add_row(platform, str(data["schools"]), str(data["links"]))

        console.print(table2)

    # Last run info
    last_run = db.get_last_run()
    if last_run:
        console.print(f"\n[dim]Last run: {last_run['started_at']} - {last_run['status']}[/dim]")
        console.print(f"[dim]Processed: {last_run['schools_processed']}, "
                     f"Succeeded: {last_run['schools_succeeded']}, "
                     f"Failed: {last_run['schools_failed']}[/dim]")


@cli.command()
@click.option("--format", "output_format", type=click.Choice(["csv", "parquet", "json"]),
              default="csv", help="Output format")
@click.option("--output", type=click.Path(), default=None,
              help="Output file path (default: data/social_media_links.<format>)")
@click.option("--wide", is_flag=True,
              help="Export in wide format (one row per school)")
def export(output_format: str, output: Optional[str], wide: bool):
    """Export scraped social media links."""
    db = ScraperDatabase()

    if output:
        output_path = Path(output)
    else:
        suffix = "_wide" if wide else ""
        output_path = DATA_DIR / f"social_media_links{suffix}.{output_format}"

    with console.status("[bold green]Exporting data..."):
        if wide:
            count = db.export_school_social_media_wide(output_path, output_format)
        else:
            count = db.export_social_media_links(output_path, output_format)

    console.print(f"[green]Exported {count} records to {output_path}[/green]")


@cli.command()
@click.option("--reset-failed", is_flag=True, help="Reset failed schools to pending")
@click.option("--reset-all", is_flag=True, help="Reset all schools to pending")
@click.option("--clear-links", is_flag=True, help="Clear all extracted links")
def reset(reset_failed: bool, reset_all: bool, clear_links: bool):
    """Reset scraping state."""
    db = ScraperDatabase()

    if reset_failed:
        with db._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("UPDATE scrape_status SET status='pending' WHERE status='failed'")
            count = cursor.rowcount
        console.print(f"[green]Reset {count} failed schools to pending[/green]")

    if reset_all:
        with db._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE scrape_status
                SET status='pending', attempts=0, error_message=NULL
                WHERE status != 'no_website'
            """)
            count = cursor.rowcount
        console.print(f"[green]Reset {count} schools to pending[/green]")

    if clear_links:
        with db._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM social_media_links")
            cursor.execute("DELETE FROM all_links")
        console.print("[green]Cleared all extracted links[/green]")


@cli.command()
@click.argument("ncessch")
def inspect(ncessch: str):
    """Inspect a specific school's data."""
    db = ScraperDatabase()

    with db._get_connection() as conn:
        cursor = conn.cursor()

        # Get school info
        cursor.execute("SELECT * FROM schools WHERE ncessch = ?", (ncessch,))
        school = cursor.fetchone()

        if not school:
            console.print(f"[red]School {ncessch} not found[/red]")
            return

        school = dict(school)

        # Get scrape status
        cursor.execute("SELECT * FROM scrape_status WHERE ncessch = ?", (ncessch,))
        status = dict(cursor.fetchone()) if cursor.fetchone() else {}

        # Get social media links
        cursor.execute("SELECT * FROM social_media_links WHERE ncessch = ?", (ncessch,))
        links = [dict(row) for row in cursor.fetchall()]

    console.print(f"\n[bold]{school.get('school_name')}[/bold]")
    console.print(f"NCES ID: {ncessch}")
    console.print(f"Location: {school.get('city')}, {school.get('state')}")
    console.print(f"Website: {school.get('website_url')}")
    console.print(f"Enrollment: {school.get('enrollment')}")

    if status:
        console.print(f"\n[cyan]Scrape Status:[/cyan] {status.get('status')}")
        if status.get("error_message"):
            console.print(f"[red]Error: {status['error_message']}[/red]")

    if links:
        console.print(f"\n[cyan]Social Media Links ({len(links)}):[/cyan]")
        for link in links:
            console.print(f"  [{link['platform']}] {link['url']}")
    else:
        console.print("\n[dim]No social media links found[/dim]")


def _display_summary(summary: dict):
    """Display scraping summary."""
    table = Table(title="Scraping Summary")
    table.add_column("Metric", style="cyan")
    table.add_column("Value", style="green")

    table.add_row("Schools Processed", str(summary["processed"]))
    table.add_row("Succeeded", str(summary["succeeded"]))
    table.add_row("Failed", str(summary["failed"]))
    table.add_row("Elapsed Time", f"{summary['elapsed_seconds']:.1f}s")
    table.add_row("Rate", f"{summary['rate_per_second']:.2f}/sec")

    console.print(table)

    if summary.get("social_media_summary"):
        table2 = Table(title="Social Media Found")
        table2.add_column("Platform", style="cyan")
        table2.add_column("Schools", style="green")

        for platform, data in sorted(summary["social_media_summary"].items(),
                                     key=lambda x: -x[1]["schools"]):
            table2.add_row(platform, str(data["schools"]))

        console.print(table2)


if __name__ == "__main__":
    cli()
