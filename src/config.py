"""Configuration for the school website scraper."""

import os
from pathlib import Path

# Base paths
PROJECT_ROOT = Path(__file__).parent.parent
DATA_DIR = PROJECT_ROOT / "data"
CHECKPOINTS_DIR = PROJECT_ROOT / "checkpoints"
LOGS_DIR = PROJECT_ROOT / "logs"

# Database
DATABASE_PATH = CHECKPOINTS_DIR / "scraper_state.db"

# NCES Data URLs - Using the NCES Edge Open Data Portal
# These are the public school universe files which contain website URLs
NCES_DATA_URLS = {
    # The most recent complete file - adjust year as needed
    "2022-23": "https://nces.ed.gov/ccd/Data/zip/ccd_sch_029_2223_w_1a_071523.zip",
    "2021-22": "https://nces.ed.gov/ccd/Data/zip/ccd_sch_029_2122_w_1a_080322.zip",
    "2020-21": "https://nces.ed.gov/ccd/Data/zip/ccd_sch_029_2021_w_1a_080621.zip",
}

# Alternative: Urban Institute API endpoint for school directory
URBAN_INSTITUTE_API = "https://educationdata.urban.org/api/v1/schools/ccd/directory/"

# Scraping configuration
SCRAPER_CONFIG = {
    # Request settings
    "timeout": 30,  # seconds
    "max_retries": 3,
    "retry_delay": 1,  # seconds, will be exponentially increased

    # Rate limiting
    "requests_per_second": 5,  # Be respectful to school servers
    "concurrent_requests": 10,  # Max parallel requests

    # User agent - identify ourselves properly
    "user_agent": "SchoolSocialMediaResearch/1.0 (Academic Research; Contact: researcher@university.edu)",

    # Response limits
    "max_response_size": 10 * 1024 * 1024,  # 10MB max per page
    "max_redirects": 5,
}

# Social media platforms to detect
SOCIAL_MEDIA_PATTERNS = {
    "facebook": [
        r"(?:https?://)?(?:www\.)?facebook\.com/[\w\.\-]+/?",
        r"(?:https?://)?(?:www\.)?fb\.com/[\w\.\-]+/?",
        r"(?:https?://)?(?:www\.)?fb\.me/[\w\.\-]+/?",
    ],
    "twitter": [
        r"(?:https?://)?(?:www\.)?twitter\.com/[\w]+/?",
        r"(?:https?://)?(?:www\.)?x\.com/[\w]+/?",
    ],
    "instagram": [
        r"(?:https?://)?(?:www\.)?instagram\.com/[\w\.\-]+/?",
        r"(?:https?://)?(?:www\.)?instagr\.am/[\w\.\-]+/?",
    ],
    "youtube": [
        r"(?:https?://)?(?:www\.)?youtube\.com/(?:channel|user|c)/[\w\-]+/?",
        r"(?:https?://)?(?:www\.)?youtube\.com/@[\w\-]+/?",
    ],
    "linkedin": [
        r"(?:https?://)?(?:www\.)?linkedin\.com/(?:company|school|in)/[\w\-]+/?",
    ],
    "tiktok": [
        r"(?:https?://)?(?:www\.)?tiktok\.com/@[\w\.\-]+/?",
    ],
    "pinterest": [
        r"(?:https?://)?(?:www\.)?pinterest\.com/[\w\-]+/?",
    ],
    "snapchat": [
        r"(?:https?://)?(?:www\.)?snapchat\.com/add/[\w\-]+/?",
    ],
    "vimeo": [
        r"(?:https?://)?(?:www\.)?vimeo\.com/[\w\-]+/?",
    ],
    "flickr": [
        r"(?:https?://)?(?:www\.)?flickr\.com/photos/[\w\-@]+/?",
    ],
}

# Known social media domains for quick detection
SOCIAL_MEDIA_DOMAINS = {
    "facebook.com", "fb.com", "fb.me",
    "twitter.com", "x.com",
    "instagram.com", "instagr.am",
    "youtube.com", "youtu.be",
    "linkedin.com",
    "tiktok.com",
    "pinterest.com",
    "snapchat.com",
    "vimeo.com",
    "flickr.com",
}

# Batch processing
BATCH_SIZE = 1000  # Schools to process before checkpoint
CHECKPOINT_INTERVAL = 300  # seconds between checkpoints

# Output formats
OUTPUT_FORMATS = ["csv", "parquet", "json"]
DEFAULT_OUTPUT_FORMAT = "parquet"
