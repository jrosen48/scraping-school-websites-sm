#!/usr/bin/env python3
"""
Full Pipeline Script for NCES School Social Media Scraping

This script runs the complete pipeline:
1. Downloads NCES school data with website URLs
2. Loads data into the database
3. Scrapes all school websites
4. Exports results

Usage:
    python scripts/run_full_pipeline.py --states TN,CA --year 2022-23
    python scripts/run_full_pipeline.py --all-states --year 2022-23
"""

import argparse
import logging
import sys
from pathlib import Path
from datetime import datetime

# Add parent directory to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from src.config import DATA_DIR, CHECKPOINTS_DIR
from src.database import ScraperDatabase
from src.nces_downloader import NCESDownloader
from src.scraper import SchoolWebsiteScraper
from scripts.download_nces_with_websites import download_all_states
import asyncio

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(f"logs/pipeline_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"),
    ]
)
logger = logging.getLogger(__name__)


def run_pipeline(states: list = None, year: str = "2022-23",
                 scrape_limit: int = None, rate: float = 5.0):
    """Run the full scraping pipeline."""

    logger.info("=" * 60)
    logger.info("NCES School Social Media Scraper - Full Pipeline")
    logger.info("=" * 60)

    # Step 1: Download NCES data
    logger.info("\n[Step 1/4] Downloading NCES school data with website URLs...")
    df = download_all_states(year=year, states=states)

    # Summary
    logger.info(f"Downloaded {len(df)} schools")
    if "website_url" in df.columns:
        has_website = df["website_url"].notna() & (df["website_url"].str.strip() != "")
        logger.info(f"Schools with websites: {has_website.sum()} ({100*has_website.mean():.1f}%)")

    # Step 2: Load into database
    logger.info("\n[Step 2/4] Loading schools into database...")
    db = ScraperDatabase()
    schools = df.to_dict("records")
    inserted = db.insert_schools(schools)
    logger.info(f"Loaded {inserted} schools into database")

    # Step 3: Run scraper
    logger.info("\n[Step 3/4] Scraping school websites for social media links...")
    status_counts = db.get_school_count_by_status()
    pending = status_counts.get("pending", 0)
    logger.info(f"Schools to scrape: {pending}")

    if pending > 0:
        config = {"requests_per_second": rate}
        scraper = SchoolWebsiteScraper(db=db, config=config)

        def progress_update(stats):
            if stats["processed"] % 100 == 0:
                logger.info(f"Progress: {stats['processed']} processed, "
                           f"{stats['succeeded']} succeeded, {stats['failed']} failed")

        summary = asyncio.run(scraper.run(
            states=states,
            limit=scrape_limit,
            progress_callback=progress_update,
        ))

        logger.info(f"\nScraping complete!")
        logger.info(f"  Processed: {summary['processed']}")
        logger.info(f"  Succeeded: {summary['succeeded']}")
        logger.info(f"  Failed: {summary['failed']}")
        logger.info(f"  Rate: {summary['rate_per_second']:.2f}/sec")
    else:
        logger.info("No schools to scrape")

    # Step 4: Export results
    logger.info("\n[Step 4/4] Exporting results...")

    # Long format (one row per link)
    output_long = DATA_DIR / f"social_media_links_{year.replace('-', '')}.csv"
    count_long = db.export_social_media_links(output_long, "csv")
    logger.info(f"Exported {count_long} links (long format) to {output_long}")

    # Wide format (one row per school)
    output_wide = DATA_DIR / f"school_social_media_{year.replace('-', '')}_wide.csv"
    count_wide = db.export_school_social_media_wide(output_wide, "csv")
    logger.info(f"Exported {count_wide} schools (wide format) to {output_wide}")

    # Also export as parquet
    parquet_path = DATA_DIR / f"social_media_links_{year.replace('-', '')}.parquet"
    db.export_social_media_links(parquet_path, "parquet")
    logger.info(f"Exported to {parquet_path}")

    # Final summary
    logger.info("\n" + "=" * 60)
    logger.info("Pipeline Complete!")
    logger.info("=" * 60)

    social_summary = db.get_social_media_summary()
    logger.info("\nSocial Media Summary:")
    for platform, data in sorted(social_summary.items(), key=lambda x: -x[1]["schools"]):
        logger.info(f"  {platform}: {data['schools']} schools, {data['links']} links")

    return {
        "schools_loaded": inserted,
        "schools_scraped": summary.get("processed", 0) if pending > 0 else 0,
        "links_found": count_long,
        "output_files": [str(output_long), str(output_wide), str(parquet_path)],
    }


def main():
    parser = argparse.ArgumentParser(description="Run full NCES school scraping pipeline")
    parser.add_argument("--states", type=str, default=None,
                        help="Comma-separated state codes (e.g., 'TN,CA,NY')")
    parser.add_argument("--all-states", action="store_true",
                        help="Process all 50 states")
    parser.add_argument("--year", type=str, default="2022-23",
                        help="School year (default: 2022-23)")
    parser.add_argument("--limit", type=int, default=None,
                        help="Limit number of schools to scrape")
    parser.add_argument("--rate", type=float, default=5.0,
                        help="Requests per second (default: 5)")

    args = parser.parse_args()

    if args.all_states:
        states = None  # None means all states
    elif args.states:
        states = [s.strip().upper() for s in args.states.split(",")]
    else:
        logger.error("Please specify --states or --all-states")
        sys.exit(1)

    # Create logs directory
    Path("logs").mkdir(exist_ok=True)

    result = run_pipeline(
        states=states,
        year=args.year,
        scrape_limit=args.limit,
        rate=args.rate,
    )

    logger.info(f"\nOutput files:")
    for f in result["output_files"]:
        logger.info(f"  {f}")


if __name__ == "__main__":
    main()
