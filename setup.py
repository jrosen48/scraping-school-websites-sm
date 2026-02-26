#!/usr/bin/env python3
"""Setup script for the NCES School Social Media Scraper."""

from setuptools import setup, find_packages

setup(
    name="school-social-media-scraper",
    version="1.0.0",
    description="Scrape social media links from US school websites using NCES data",
    author="Research Team",
    python_requires=">=3.9",
    packages=find_packages(),
    install_requires=[
        "requests>=2.31.0",
        "aiohttp>=3.9.0",
        "beautifulsoup4>=4.12.0",
        "lxml>=5.0.0",
        "pandas>=2.1.0",
        "pyarrow>=14.0.0",
        "aiolimiter>=1.1.0",
        "tenacity>=8.2.0",
        "tldextract>=5.1.0",
        "validators>=0.22.0",
        "tqdm>=4.66.0",
        "rich>=13.7.0",
        "click>=8.1.0",
        "aiofiles>=23.2.0",
    ],
    entry_points={
        "console_scripts": [
            "school-scraper=main:cli",
        ],
    },
)
