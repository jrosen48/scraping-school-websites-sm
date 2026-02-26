"""Database module for tracking scraping progress and storing results."""

import sqlite3
import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Optional, List, Dict, Any, Tuple
from contextlib import contextmanager

from .config import DATABASE_PATH, CHECKPOINTS_DIR

logger = logging.getLogger(__name__)


class ScraperDatabase:
    """SQLite database for managing scraper state and results."""

    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = db_path or DATABASE_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextmanager
    def _get_connection(self):
        """Context manager for database connections."""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self):
        """Initialize database tables."""
        with self._get_connection() as conn:
            cursor = conn.cursor()

            # Schools table - stores NCES school data
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS schools (
                    ncessch TEXT PRIMARY KEY,
                    school_name TEXT,
                    lea_name TEXT,
                    state TEXT,
                    city TEXT,
                    website_url TEXT,
                    phone TEXT,
                    school_level TEXT,
                    school_type TEXT,
                    enrollment INTEGER,
                    latitude REAL,
                    longitude REAL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    raw_data TEXT  -- JSON of full NCES record
                )
            """)

            # Scraping status table
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS scrape_status (
                    ncessch TEXT PRIMARY KEY,
                    status TEXT NOT NULL,  -- pending, in_progress, completed, failed, no_website
                    attempts INTEGER DEFAULT 0,
                    last_attempt TIMESTAMP,
                    error_message TEXT,
                    http_status INTEGER,
                    response_time_ms INTEGER,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (ncessch) REFERENCES schools(ncessch)
                )
            """)

            # Social media links table
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS social_media_links (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ncessch TEXT NOT NULL,
                    platform TEXT NOT NULL,  -- facebook, twitter, etc.
                    url TEXT NOT NULL,
                    found_in_href INTEGER DEFAULT 1,  -- 1 if in href, 0 if in text
                    link_text TEXT,  -- anchor text if available
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (ncessch) REFERENCES schools(ncessch),
                    UNIQUE(ncessch, platform, url)
                )
            """)

            # All links found (for comprehensive analysis)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS all_links (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ncessch TEXT NOT NULL,
                    url TEXT NOT NULL,
                    domain TEXT,
                    link_text TEXT,
                    is_social_media INTEGER DEFAULT 0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (ncessch) REFERENCES schools(ncessch)
                )
            """)

            # Run metadata
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    ended_at TIMESTAMP,
                    schools_processed INTEGER DEFAULT 0,
                    schools_succeeded INTEGER DEFAULT 0,
                    schools_failed INTEGER DEFAULT 0,
                    status TEXT DEFAULT 'running',  -- running, completed, interrupted
                    config TEXT  -- JSON of run configuration
                )
            """)

            # Create indexes for performance
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_scrape_status ON scrape_status(status)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_social_platform ON social_media_links(platform)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_links_ncessch ON all_links(ncessch)")

            conn.commit()
            logger.info(f"Database initialized at {self.db_path}")

    # ==================== Schools ====================

    def insert_schools(self, schools: List[Dict[str, Any]]) -> int:
        """Insert multiple schools from NCES data."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            inserted = 0

            for school in schools:
                try:
                    cursor.execute("""
                        INSERT OR REPLACE INTO schools
                        (ncessch, school_name, lea_name, state, city, website_url,
                         phone, school_level, school_type, enrollment, latitude, longitude, raw_data)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        school.get("ncessch"),
                        school.get("school_name"),
                        school.get("lea_name"),
                        school.get("state"),
                        school.get("city"),
                        school.get("website_url"),
                        school.get("phone"),
                        school.get("school_level"),
                        school.get("school_type"),
                        school.get("enrollment"),
                        school.get("latitude"),
                        school.get("longitude"),
                        json.dumps(school),
                    ))

                    # Initialize scrape status
                    status = "pending" if school.get("website_url") else "no_website"
                    cursor.execute("""
                        INSERT OR IGNORE INTO scrape_status (ncessch, status)
                        VALUES (?, ?)
                    """, (school.get("ncessch"), status))

                    inserted += 1
                except sqlite3.Error as e:
                    logger.warning(f"Error inserting school {school.get('ncessch')}: {e}")

            conn.commit()
            logger.info(f"Inserted {inserted} schools")
            return inserted

    def get_schools_to_scrape(self, limit: Optional[int] = None,
                               states: Optional[List[str]] = None) -> List[Dict[str, Any]]:
        """Get schools that need to be scraped."""
        with self._get_connection() as conn:
            cursor = conn.cursor()

            query = """
                SELECT s.ncessch, s.school_name, s.website_url, s.state, s.city,
                       ss.attempts, ss.status
                FROM schools s
                JOIN scrape_status ss ON s.ncessch = ss.ncessch
                WHERE ss.status IN ('pending', 'failed')
                AND s.website_url IS NOT NULL
                AND s.website_url != ''
            """
            params = []

            if states:
                placeholders = ",".join("?" * len(states))
                query += f" AND s.state IN ({placeholders})"
                params.extend(states)

            # Prioritize schools that haven't been tried, then failed ones with fewer attempts
            query += " ORDER BY ss.attempts ASC, ss.last_attempt ASC"

            if limit:
                query += " LIMIT ?"
                params.append(limit)

            cursor.execute(query, params)
            return [dict(row) for row in cursor.fetchall()]

    def get_school_count_by_status(self) -> Dict[str, int]:
        """Get count of schools by scrape status."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT status, COUNT(*) as count
                FROM scrape_status
                GROUP BY status
            """)
            return {row["status"]: row["count"] for row in cursor.fetchall()}

    # ==================== Scrape Status ====================

    def update_scrape_status(self, ncessch: str, status: str,
                             error_message: Optional[str] = None,
                             http_status: Optional[int] = None,
                             response_time_ms: Optional[int] = None):
        """Update the scrape status for a school."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE scrape_status
                SET status = ?,
                    attempts = attempts + 1,
                    last_attempt = ?,
                    error_message = ?,
                    http_status = ?,
                    response_time_ms = ?,
                    updated_at = ?
                WHERE ncessch = ?
            """, (
                status,
                datetime.now().isoformat(),
                error_message,
                http_status,
                response_time_ms,
                datetime.now().isoformat(),
                ncessch,
            ))

    def mark_in_progress(self, ncessch_list: List[str]):
        """Mark multiple schools as in progress."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.executemany("""
                UPDATE scrape_status
                SET status = 'in_progress',
                    updated_at = ?
                WHERE ncessch = ?
            """, [(datetime.now().isoformat(), ncessch) for ncessch in ncessch_list])

    def reset_stale_in_progress(self, timeout_minutes: int = 30):
        """Reset schools that have been 'in_progress' for too long."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE scrape_status
                SET status = 'pending',
                    updated_at = ?
                WHERE status = 'in_progress'
                AND updated_at < datetime('now', ? || ' minutes')
            """, (datetime.now().isoformat(), f"-{timeout_minutes}"))
            reset_count = cursor.rowcount
            if reset_count > 0:
                logger.info(f"Reset {reset_count} stale in_progress schools")
            return reset_count

    # ==================== Social Media Links ====================

    def insert_social_media_links(self, ncessch: str, links: List[Dict[str, Any]]):
        """Insert social media links found for a school."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            for link in links:
                try:
                    cursor.execute("""
                        INSERT OR IGNORE INTO social_media_links
                        (ncessch, platform, url, found_in_href, link_text)
                        VALUES (?, ?, ?, ?, ?)
                    """, (
                        ncessch,
                        link.get("platform"),
                        link.get("url"),
                        1 if link.get("found_in_href", True) else 0,
                        link.get("link_text"),
                    ))
                except sqlite3.Error as e:
                    logger.warning(f"Error inserting link for {ncessch}: {e}")

    def insert_all_links(self, ncessch: str, links: List[Dict[str, Any]]):
        """Insert all links found on a page."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            for link in links:
                try:
                    cursor.execute("""
                        INSERT INTO all_links
                        (ncessch, url, domain, link_text, is_social_media)
                        VALUES (?, ?, ?, ?, ?)
                    """, (
                        ncessch,
                        link.get("url"),
                        link.get("domain"),
                        link.get("link_text"),
                        1 if link.get("is_social_media", False) else 0,
                    ))
                except sqlite3.Error as e:
                    logger.warning(f"Error inserting all_link for {ncessch}: {e}")

    def get_social_media_summary(self) -> Dict[str, int]:
        """Get summary of social media links by platform."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT platform, COUNT(DISTINCT ncessch) as school_count, COUNT(*) as link_count
                FROM social_media_links
                GROUP BY platform
                ORDER BY school_count DESC
            """)
            return {row["platform"]: {"schools": row["school_count"], "links": row["link_count"]}
                    for row in cursor.fetchall()}

    # ==================== Run Management ====================

    def start_run(self, config: Dict[str, Any]) -> int:
        """Start a new scraping run."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO runs (config)
                VALUES (?)
            """, (json.dumps(config),))
            run_id = cursor.lastrowid
            logger.info(f"Started run {run_id}")
            return run_id

    def update_run(self, run_id: int, processed: int, succeeded: int, failed: int):
        """Update run statistics."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE runs
                SET schools_processed = ?,
                    schools_succeeded = ?,
                    schools_failed = ?
                WHERE id = ?
            """, (processed, succeeded, failed, run_id))

    def end_run(self, run_id: int, status: str = "completed"):
        """End a scraping run."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE runs
                SET ended_at = ?,
                    status = ?
                WHERE id = ?
            """, (datetime.now().isoformat(), status, run_id))
            logger.info(f"Ended run {run_id} with status {status}")

    def get_last_run(self) -> Optional[Dict[str, Any]]:
        """Get the most recent run."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT * FROM runs ORDER BY id DESC LIMIT 1
            """)
            row = cursor.fetchone()
            return dict(row) if row else None

    # ==================== Export ====================

    def export_social_media_links(self, output_path: Path, format: str = "csv"):
        """Export social media links with school information."""
        import pandas as pd

        with self._get_connection() as conn:
            query = """
                SELECT
                    s.ncessch,
                    s.school_name,
                    s.lea_name,
                    s.state,
                    s.city,
                    s.website_url,
                    s.enrollment,
                    s.school_level,
                    s.school_type,
                    sm.platform,
                    sm.url as social_media_url,
                    sm.link_text
                FROM schools s
                JOIN social_media_links sm ON s.ncessch = sm.ncessch
                ORDER BY s.state, s.school_name, sm.platform
            """
            df = pd.read_sql_query(query, conn)

        output_path.parent.mkdir(parents=True, exist_ok=True)

        if format == "csv":
            df.to_csv(output_path.with_suffix(".csv"), index=False)
        elif format == "parquet":
            df.to_parquet(output_path.with_suffix(".parquet"), index=False)
        elif format == "json":
            df.to_json(output_path.with_suffix(".json"), orient="records", indent=2)

        logger.info(f"Exported {len(df)} social media links to {output_path}")
        return len(df)

    def export_school_social_media_wide(self, output_path: Path, format: str = "csv"):
        """Export social media links in wide format (one row per school)."""
        import pandas as pd

        with self._get_connection() as conn:
            # Get school data
            schools_df = pd.read_sql_query("""
                SELECT ncessch, school_name, lea_name, state, city,
                       website_url, enrollment, school_level, school_type
                FROM schools
            """, conn)

            # Get social media links pivoted
            links_df = pd.read_sql_query("""
                SELECT ncessch, platform,
                       GROUP_CONCAT(url, ' | ') as urls
                FROM social_media_links
                GROUP BY ncessch, platform
            """, conn)

        # Pivot to wide format
        if not links_df.empty:
            wide_links = links_df.pivot(index='ncessch', columns='platform', values='urls')
            wide_links.columns = [f"social_{col}" for col in wide_links.columns]
            wide_links = wide_links.reset_index()

            # Merge with school data
            result = schools_df.merge(wide_links, on='ncessch', how='left')
        else:
            result = schools_df

        output_path.parent.mkdir(parents=True, exist_ok=True)

        if format == "csv":
            result.to_csv(output_path.with_suffix(".csv"), index=False)
        elif format == "parquet":
            result.to_parquet(output_path.with_suffix(".parquet"), index=False)
        elif format == "json":
            result.to_json(output_path.with_suffix(".json"), orient="records", indent=2)

        logger.info(f"Exported {len(result)} schools (wide format) to {output_path}")
        return len(result)
