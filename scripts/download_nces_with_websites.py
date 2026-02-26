#!/usr/bin/env python3
"""
Download NCES CCD School Data with Website URLs

The full NCES Common Core of Data includes school website URLs, but this field
is not always included in aggregated datasets. This script downloads the complete
data files directly from NCES.

Data Source:
- NCES Common Core of Data (CCD)
- Public School Universe Survey
- https://nces.ed.gov/ccd/pubschuniv.asp
"""

import os
import sys
import zipfile
import logging
from pathlib import Path
from typing import Optional, List, Dict
import requests
import pandas as pd

# Add parent directory to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from src.config import DATA_DIR

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

# NCES CCD Data Files - Public School Universe Survey
# These files contain the WEBSITE field
# Format: ccd_sch_029_YYYY_w_1a_MMDDYY.zip
NCES_CCD_FILES = {
    # Year: (URL, expected CSV name pattern)
    "2022-23": {
        "url": "https://nces.ed.gov/ccd/data/zip/ccd_sch_029_2223_w_1a_071523.zip",
        "file_pattern": "ccd_sch_029_2223",
    },
    "2021-22": {
        "url": "https://nces.ed.gov/ccd/data/zip/ccd_sch_029_2122_w_1a_080322.zip",
        "file_pattern": "ccd_sch_029_2122",
    },
    "2020-21": {
        "url": "https://nces.ed.gov/ccd/data/zip/ccd_sch_029_2021_w_1a_080621.zip",
        "file_pattern": "ccd_sch_029_2021",
    },
    "2019-20": {
        "url": "https://nces.ed.gov/ccd/data/zip/ccd_sch_029_1920_w_1a_082120.zip",
        "file_pattern": "ccd_sch_029_1920",
    },
}

# Column mapping from NCES to standard names
COLUMN_MAP = {
    "NCESSCH": "ncessch",
    "LEAID": "leaid",
    "ST": "state",
    "SCH_NAME": "school_name",
    "LEA_NAME": "lea_name",
    "LCITY": "city",
    "LZIP": "zip",
    "LSTREET1": "street_address",
    "PHONE": "phone",
    "WEBSITE": "website_url",  # This is the key field!
    "SY_STATUS": "school_status",
    "SCHOOL_LEVEL": "school_level",
    "SCHOOL_TYPE": "school_type",
    "VIRTUAL": "virtual",
    "CHARTER": "charter",
    "MAGNET": "magnet",
    "MEMBER": "enrollment",
    "LAT": "latitude",
    "LON": "longitude",
    "ULOCALE": "urban_locale",
}


def download_nces_file(year: str, output_dir: Optional[Path] = None) -> Path:
    """Download NCES CCD file for a given year."""
    if year not in NCES_CCD_FILES:
        available = ", ".join(NCES_CCD_FILES.keys())
        raise ValueError(f"Year {year} not available. Choose from: {available}")

    output_dir = output_dir or DATA_DIR / "raw" / "nces"
    output_dir.mkdir(parents=True, exist_ok=True)

    file_info = NCES_CCD_FILES[year]
    url = file_info["url"]
    filename = url.split("/")[-1]
    zip_path = output_dir / filename

    if zip_path.exists():
        logger.info(f"File already exists: {zip_path}")
        return zip_path

    logger.info(f"Downloading NCES CCD data for {year} from {url}...")

    response = requests.get(url, stream=True, timeout=300)
    response.raise_for_status()

    total_size = int(response.headers.get("content-length", 0))
    downloaded = 0

    with open(zip_path, "wb") as f:
        for chunk in response.iter_content(chunk_size=8192):
            f.write(chunk)
            downloaded += len(chunk)
            if total_size > 0:
                pct = 100 * downloaded / total_size
                print(f"\rDownloading: {pct:.1f}%", end="", flush=True)

    print()
    logger.info(f"Downloaded to {zip_path}")
    return zip_path


def extract_and_process(zip_path: Path, year: str) -> pd.DataFrame:
    """Extract and process the NCES CCD file."""
    logger.info(f"Extracting {zip_path}...")

    with zipfile.ZipFile(zip_path, "r") as zf:
        # Find the main CSV file
        csv_files = [f for f in zf.namelist() if f.endswith(".csv")]
        if not csv_files:
            raise ValueError(f"No CSV files found in {zip_path}")

        # Use the first CSV (usually only one)
        csv_file = csv_files[0]
        logger.info(f"Processing {csv_file}...")

        with zf.open(csv_file) as f:
            # Try different encodings
            for encoding in ["utf-8", "latin-1", "cp1252"]:
                try:
                    df = pd.read_csv(f, encoding=encoding, low_memory=False, dtype=str)
                    break
                except UnicodeDecodeError:
                    f.seek(0)
                    continue
            else:
                raise ValueError("Could not decode CSV file")

    logger.info(f"Loaded {len(df)} rows with {len(df.columns)} columns")

    # Check for WEBSITE column
    columns_upper = {col.upper(): col for col in df.columns}
    if "WEBSITE" in columns_upper:
        website_col = columns_upper["WEBSITE"]
        has_website = df[website_col].notna() & (df[website_col] != "")
        logger.info(f"Found WEBSITE column with {has_website.sum()} non-empty values")
    else:
        logger.warning("WEBSITE column not found in data!")
        logger.info(f"Available columns: {list(df.columns)}")

    # Rename columns
    rename_map = {}
    for nces_name, std_name in COLUMN_MAP.items():
        if nces_name in columns_upper:
            rename_map[columns_upper[nces_name]] = std_name

    df = df.rename(columns=rename_map)

    # Keep only relevant columns plus any extras
    keep_cols = [col for col in COLUMN_MAP.values() if col in df.columns]
    df = df[keep_cols]

    # Filter to open schools only
    if "school_status" in df.columns:
        # Status 1 = Open
        df = df[df["school_status"].isin(["1", "Open", 1])]
        logger.info(f"Filtered to {len(df)} open schools")

    # Clean up
    df["ncessch"] = df["ncessch"].astype(str).str.strip()
    df = df.drop_duplicates(subset=["ncessch"])

    return df


def download_all_states(year: str = "2022-23",
                        states: Optional[List[str]] = None,
                        output_dir: Optional[Path] = None) -> pd.DataFrame:
    """
    Download and process NCES data for all states (or specified states).

    Returns:
        DataFrame with all schools including website URLs
    """
    # Download file
    zip_path = download_nces_file(year, output_dir)

    # Extract and process
    df = extract_and_process(zip_path, year)

    # Filter by states if specified
    if states:
        states_upper = [s.upper() for s in states]
        df = df[df["state"].isin(states_upper)]
        logger.info(f"Filtered to {len(df)} schools in states: {states_upper}")

    # Summary statistics
    logger.info("\n=== Summary ===")
    logger.info(f"Total schools: {len(df)}")
    logger.info(f"States: {df['state'].nunique()}")

    if "website_url" in df.columns:
        has_website = df["website_url"].notna() & (df["website_url"].str.strip() != "")
        logger.info(f"Schools with website: {has_website.sum()} ({100*has_website.mean():.1f}%)")
    else:
        logger.warning("No website_url column in data")

    return df


def main():
    """Main entry point."""
    import argparse

    parser = argparse.ArgumentParser(description="Download NCES CCD data with website URLs")
    parser.add_argument("--year", default="2022-23",
                        choices=list(NCES_CCD_FILES.keys()),
                        help="School year to download")
    parser.add_argument("--states", type=str, default=None,
                        help="Comma-separated state codes (e.g., 'TN,CA,NY')")
    parser.add_argument("--output", type=str, default=None,
                        help="Output CSV path")

    args = parser.parse_args()

    states = [s.strip() for s in args.states.split(",")] if args.states else None

    df = download_all_states(year=args.year, states=states)

    # Save output
    if args.output:
        output_path = Path(args.output)
    else:
        suffix = f"_{args.states.replace(',', '_')}" if args.states else ""
        output_path = DATA_DIR / f"nces_schools_{args.year.replace('-', '')}{suffix}.csv"

    output_path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(output_path, index=False)
    logger.info(f"Saved to {output_path}")

    # Also save as parquet
    parquet_path = output_path.with_suffix(".parquet")
    df.to_parquet(parquet_path, index=False)
    logger.info(f"Saved to {parquet_path}")


if __name__ == "__main__":
    main()
