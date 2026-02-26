"""Robust async web scraper with checkpointing."""

import asyncio
import logging
import time
import signal
from datetime import datetime
from typing import Optional, List, Dict, Any, Callable
from dataclasses import dataclass, field
import aiohttp
from aiohttp import ClientTimeout, TCPConnector
from aiolimiter import AsyncLimiter
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type

from .config import SCRAPER_CONFIG, BATCH_SIZE, CHECKPOINT_INTERVAL
from .database import ScraperDatabase
from .social_media_extractor import SocialMediaExtractor
from .nces_downloader import validate_website_url

logger = logging.getLogger(__name__)


@dataclass
class ScrapeResult:
    """Result of scraping a single school website."""
    ncessch: str
    success: bool
    status: str  # completed, failed, timeout, no_website, error
    http_status: Optional[int] = None
    response_time_ms: Optional[int] = None
    error_message: Optional[str] = None
    social_media_links: List[Dict[str, Any]] = field(default_factory=list)
    all_links: List[Dict[str, Any]] = field(default_factory=list)
    meta_info: Dict[str, Any] = field(default_factory=dict)


class SchoolWebsiteScraper:
    """
    Async scraper for school websites with checkpointing and resumption.

    Features:
    - Async/concurrent scraping with rate limiting
    - Automatic retry with exponential backoff
    - Checkpoint and resume capability
    - Graceful shutdown handling
    - Progress tracking
    """

    def __init__(self, db: Optional[ScraperDatabase] = None, config: Optional[Dict[str, Any]] = None):
        self.db = db or ScraperDatabase()
        self.config = {**SCRAPER_CONFIG, **(config or {})}

        self.extractor = SocialMediaExtractor()
        self.rate_limiter = AsyncLimiter(
            self.config["requests_per_second"],
            1.0  # time period in seconds
        )

        # Shutdown handling
        self._shutdown_requested = False
        self._current_run_id: Optional[int] = None

        # Statistics
        self.stats = {
            "processed": 0,
            "succeeded": 0,
            "failed": 0,
            "start_time": None,
        }

    def setup_signal_handlers(self):
        """Setup graceful shutdown handlers."""
        def signal_handler(signum, frame):
            logger.warning(f"Received signal {signum}, initiating graceful shutdown...")
            self._shutdown_requested = True

        signal.signal(signal.SIGINT, signal_handler)
        signal.signal(signal.SIGTERM, signal_handler)

    async def scrape_single_url(self, session: aiohttp.ClientSession,
                                 school: Dict[str, Any]) -> ScrapeResult:
        """Scrape a single school website."""
        ncessch = school["ncessch"]
        url = school.get("website_url")

        # Validate URL
        validated_url = validate_website_url(url)
        if not validated_url:
            return ScrapeResult(
                ncessch=ncessch,
                success=False,
                status="no_website",
                error_message="Invalid or missing website URL"
            )

        start_time = time.time()

        try:
            # Rate limit
            async with self.rate_limiter:
                async with session.get(
                    validated_url,
                    allow_redirects=True,
                    max_redirects=self.config["max_redirects"],
                ) as response:
                    response_time_ms = int((time.time() - start_time) * 1000)

                    if response.status != 200:
                        return ScrapeResult(
                            ncessch=ncessch,
                            success=False,
                            status="failed",
                            http_status=response.status,
                            response_time_ms=response_time_ms,
                            error_message=f"HTTP {response.status}"
                        )

                    # Read content with size limit
                    content = await response.content.read(self.config["max_response_size"])

                    # Detect encoding
                    encoding = response.charset or "utf-8"
                    try:
                        html = content.decode(encoding)
                    except UnicodeDecodeError:
                        try:
                            html = content.decode("latin-1")
                        except UnicodeDecodeError:
                            html = content.decode("utf-8", errors="ignore")

                    # Extract social media links
                    extraction_result = self.extractor.extract_from_html(html, str(response.url))
                    meta_info = self.extractor.extract_social_media_meta_tags(html)

                    return ScrapeResult(
                        ncessch=ncessch,
                        success=True,
                        status="completed",
                        http_status=response.status,
                        response_time_ms=response_time_ms,
                        social_media_links=extraction_result["social_media_links"],
                        all_links=extraction_result["all_links"],
                        meta_info=meta_info,
                    )

        except asyncio.TimeoutError:
            return ScrapeResult(
                ncessch=ncessch,
                success=False,
                status="timeout",
                response_time_ms=int((time.time() - start_time) * 1000),
                error_message="Request timed out"
            )
        except aiohttp.ClientError as e:
            return ScrapeResult(
                ncessch=ncessch,
                success=False,
                status="failed",
                response_time_ms=int((time.time() - start_time) * 1000),
                error_message=f"Client error: {str(e)[:200]}"
            )
        except Exception as e:
            logger.exception(f"Unexpected error scraping {ncessch}")
            return ScrapeResult(
                ncessch=ncessch,
                success=False,
                status="error",
                response_time_ms=int((time.time() - start_time) * 1000),
                error_message=f"Unexpected error: {str(e)[:200]}"
            )

    async def process_batch(self, session: aiohttp.ClientSession,
                            schools: List[Dict[str, Any]],
                            progress_callback: Optional[Callable[[int, int], None]] = None) -> List[ScrapeResult]:
        """Process a batch of schools concurrently."""
        tasks = [
            self.scrape_single_url(session, school)
            for school in schools
        ]

        results = []
        for i, coro in enumerate(asyncio.as_completed(tasks)):
            if self._shutdown_requested:
                logger.warning("Shutdown requested, stopping batch processing")
                break

            result = await coro
            results.append(result)

            # Update statistics
            self.stats["processed"] += 1
            if result.success:
                self.stats["succeeded"] += 1
            else:
                self.stats["failed"] += 1

            # Save result to database
            self._save_result(result)

            # Progress callback
            if progress_callback:
                progress_callback(i + 1, len(schools))

        return results

    def _save_result(self, result: ScrapeResult):
        """Save a scrape result to the database."""
        # Update scrape status
        self.db.update_scrape_status(
            ncessch=result.ncessch,
            status=result.status,
            error_message=result.error_message,
            http_status=result.http_status,
            response_time_ms=result.response_time_ms,
        )

        # Save social media links
        if result.social_media_links:
            self.db.insert_social_media_links(result.ncessch, result.social_media_links)

        # Optionally save all links (can be disabled for space)
        # if result.all_links:
        #     self.db.insert_all_links(result.ncessch, result.all_links)

    async def run(self,
                  states: Optional[List[str]] = None,
                  limit: Optional[int] = None,
                  batch_size: int = BATCH_SIZE,
                  progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None) -> Dict[str, Any]:
        """
        Run the scraper.

        Args:
            states: List of state abbreviations to filter (None for all)
            limit: Maximum number of schools to scrape (None for all)
            batch_size: Number of schools to process per batch
            progress_callback: Callback for progress updates

        Returns:
            Summary statistics
        """
        self.setup_signal_handlers()

        # Reset stale in_progress records from previous interrupted runs
        self.db.reset_stale_in_progress(timeout_minutes=30)

        # Start run tracking
        run_config = {
            "states": states,
            "limit": limit,
            "batch_size": batch_size,
            "config": self.config,
        }
        self._current_run_id = self.db.start_run(run_config)

        self.stats = {
            "processed": 0,
            "succeeded": 0,
            "failed": 0,
            "start_time": datetime.now(),
        }

        # Setup HTTP session
        timeout = ClientTimeout(total=self.config["timeout"])
        connector = TCPConnector(
            limit=self.config["concurrent_requests"],
            ttl_dns_cache=300,
        )
        headers = {"User-Agent": self.config["user_agent"]}

        async with aiohttp.ClientSession(
            timeout=timeout,
            connector=connector,
            headers=headers,
        ) as session:

            total_processed = 0
            last_checkpoint = time.time()

            while True:
                if self._shutdown_requested:
                    logger.info("Shutdown requested, stopping scraper")
                    break

                # Get next batch of schools
                schools = self.db.get_schools_to_scrape(
                    limit=min(batch_size, limit - total_processed) if limit else batch_size,
                    states=states,
                )

                if not schools:
                    logger.info("No more schools to scrape")
                    break

                # Mark as in progress
                ncessch_list = [s["ncessch"] for s in schools]
                self.db.mark_in_progress(ncessch_list)

                logger.info(f"Processing batch of {len(schools)} schools...")

                # Process batch
                await self.process_batch(session, schools)

                total_processed += len(schools)

                # Checkpoint
                if time.time() - last_checkpoint > CHECKPOINT_INTERVAL:
                    self._checkpoint()
                    last_checkpoint = time.time()

                # Progress update
                if progress_callback:
                    progress_callback({
                        "processed": self.stats["processed"],
                        "succeeded": self.stats["succeeded"],
                        "failed": self.stats["failed"],
                        "elapsed": (datetime.now() - self.stats["start_time"]).total_seconds(),
                    })

                # Check limit
                if limit and total_processed >= limit:
                    logger.info(f"Reached limit of {limit} schools")
                    break

        # Final checkpoint and cleanup
        self._checkpoint()

        end_status = "interrupted" if self._shutdown_requested else "completed"
        self.db.end_run(self._current_run_id, status=end_status)

        return self._get_summary()

    def _checkpoint(self):
        """Save checkpoint to database."""
        if self._current_run_id:
            self.db.update_run(
                self._current_run_id,
                processed=self.stats["processed"],
                succeeded=self.stats["succeeded"],
                failed=self.stats["failed"],
            )
            logger.info(f"Checkpoint: processed={self.stats['processed']}, "
                       f"succeeded={self.stats['succeeded']}, failed={self.stats['failed']}")

    def _get_summary(self) -> Dict[str, Any]:
        """Get summary statistics."""
        elapsed = (datetime.now() - self.stats["start_time"]).total_seconds() if self.stats["start_time"] else 0
        rate = self.stats["processed"] / elapsed if elapsed > 0 else 0

        status_counts = self.db.get_school_count_by_status()
        social_summary = self.db.get_social_media_summary()

        return {
            "processed": self.stats["processed"],
            "succeeded": self.stats["succeeded"],
            "failed": self.stats["failed"],
            "elapsed_seconds": elapsed,
            "rate_per_second": rate,
            "status_counts": status_counts,
            "social_media_summary": social_summary,
            "shutdown_requested": self._shutdown_requested,
        }


def run_scraper_sync(states: Optional[List[str]] = None,
                     limit: Optional[int] = None,
                     batch_size: int = BATCH_SIZE,
                     db_path: Optional[str] = None) -> Dict[str, Any]:
    """
    Synchronous wrapper for running the scraper.

    This is the main entry point for running the scraper from CLI or scripts.
    """
    from pathlib import Path

    db = ScraperDatabase(Path(db_path) if db_path else None)
    scraper = SchoolWebsiteScraper(db=db)

    return asyncio.run(scraper.run(
        states=states,
        limit=limit,
        batch_size=batch_size,
    ))
