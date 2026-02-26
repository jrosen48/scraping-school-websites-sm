"""Download and process NCES school data with website URLs."""

import logging
import requests
import zipfile
import io
import re
from pathlib import Path
from typing import Optional, List, Dict, Any, Generator
import pandas as pd

from .config import DATA_DIR, NCES_DATA_URLS, URBAN_INSTITUTE_API

logger = logging.getLogger(__name__)


class NCESDownloader:
    """Download and process NCES Common Core of Data (CCD) school files."""

    # Column mappings for different NCES file versions
    # The CCD files use different column names across years
    COLUMN_MAPPINGS = {
        # Standard column names to our internal names
        "NCESSCH": "ncessch",
        "SCH_NAME": "school_name",
        "SCHNAM": "school_name",
        "LEA_NAME": "lea_name",
        "LEANM": "lea_name",
        "LCITY": "city",
        "LSTATE": "state",
        "MSTATE": "state",
        "LZIP": "zip",
        "PHONE": "phone",
        "WEBSITE": "website_url",
        "SCH_TYPE": "school_type",
        "LEVEL": "school_level",
        "SCHOOL_LEVEL": "school_level",
        "STATUS": "school_status",
        "SCHOOL_STATUS": "school_status",
        "MEMBER": "enrollment",
        "TOTAL": "enrollment",
        "LAT": "latitude",
        "LON": "longitude",
        "LATITUDE": "latitude",
        "LONGITUDE": "longitude",
        "LSTREET1": "street_address",
    }

    def __init__(self, data_dir: Optional[Path] = None):
        self.data_dir = data_dir or DATA_DIR
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.raw_dir = self.data_dir / "raw"
        self.raw_dir.mkdir(parents=True, exist_ok=True)

    def download_nces_file(self, year: str = "2022-23") -> Path:
        """Download NCES CCD school file for a specific year."""
        if year not in NCES_DATA_URLS:
            available = ", ".join(NCES_DATA_URLS.keys())
            raise ValueError(f"Year {year} not available. Choose from: {available}")

        url = NCES_DATA_URLS[year]
        filename = url.split("/")[-1]
        output_path = self.raw_dir / filename

        if output_path.exists():
            logger.info(f"File already exists: {output_path}")
            return output_path

        logger.info(f"Downloading NCES data from {url}")
        response = requests.get(url, stream=True, timeout=120)
        response.raise_for_status()

        with open(output_path, "wb") as f:
            for chunk in response.iter_content(chunk_size=8192):
                f.write(chunk)

        logger.info(f"Downloaded to {output_path}")
        return output_path

    def extract_and_process_nces(self, zip_path: Path) -> pd.DataFrame:
        """Extract and process NCES CCD zip file."""
        logger.info(f"Extracting {zip_path}")

        with zipfile.ZipFile(zip_path, "r") as zf:
            # Find the main data file (usually CSV or TXT)
            data_files = [f for f in zf.namelist()
                         if f.endswith((".csv", ".txt")) and not f.startswith("__")]

            if not data_files:
                raise ValueError(f"No data files found in {zip_path}")

            # Use the largest file (usually the main data file)
            data_file = max(data_files, key=lambda f: zf.getinfo(f).file_size)
            logger.info(f"Processing {data_file}")

            with zf.open(data_file) as f:
                # Try to read with different encodings
                for encoding in ["utf-8", "latin-1", "cp1252"]:
                    try:
                        df = pd.read_csv(f, encoding=encoding, low_memory=False)
                        break
                    except UnicodeDecodeError:
                        f.seek(0)
                        continue
                else:
                    raise ValueError("Could not decode file with any encoding")

        return self._standardize_columns(df)

    def _standardize_columns(self, df: pd.DataFrame) -> pd.DataFrame:
        """Standardize column names across different NCES file versions."""
        # Create case-insensitive mapping
        upper_columns = {col.upper(): col for col in df.columns}

        # Rename columns using our mapping
        rename_map = {}
        for old_name, new_name in self.COLUMN_MAPPINGS.items():
            if old_name in upper_columns:
                rename_map[upper_columns[old_name]] = new_name

        df = df.rename(columns=rename_map)

        # Ensure required columns exist
        required = ["ncessch", "school_name"]
        missing = [col for col in required if col not in df.columns]
        if missing:
            raise ValueError(f"Missing required columns: {missing}")

        return df

    def fetch_from_urban_institute(self,
                                   year: int = 2022,
                                   states: Optional[List[str]] = None,
                                   batch_size: int = 10000) -> Generator[pd.DataFrame, None, None]:
        """
        Fetch school data from Urban Institute Education Data Portal API.

        This API provides cleaner data but may not include website URLs.
        Use as a fallback or for verification.
        """
        logger.info(f"Fetching from Urban Institute API for year {year}")

        base_url = f"{URBAN_INSTITUTE_API}{year}/"

        # Build filter parameters
        params = {
            "school_status": 1,  # Open schools only
        }

        if states:
            # The API uses FIPS codes, need to convert state abbreviations
            # For now, just filter after fetching
            pass

        offset = 0
        total_fetched = 0

        while True:
            params["offset"] = offset
            params["limit"] = batch_size

            try:
                response = requests.get(base_url, params=params, timeout=60)
                response.raise_for_status()
                data = response.json()

                results = data.get("results", [])
                if not results:
                    break

                df = pd.DataFrame(results)

                # Filter by states if specified
                if states and "state_location" in df.columns:
                    df = df[df["state_location"].isin(states)]

                # Map to our standard column names
                column_map = {
                    "ncessch": "ncessch",
                    "school_name": "school_name",
                    "lea_name": "lea_name",
                    "city_location": "city",
                    "state_location": "state",
                    "zip_location": "zip",
                    "phone": "phone",
                    "latitude": "latitude",
                    "longitude": "longitude",
                    "school_level": "school_level",
                    "school_type": "school_type",
                    "enrollment": "enrollment",
                }
                df = df.rename(columns={k: v for k, v in column_map.items() if k in df.columns})

                total_fetched += len(df)
                logger.info(f"Fetched {total_fetched} schools so far...")

                yield df

                offset += batch_size

                # Check if we've reached the end
                if len(results) < batch_size:
                    break

            except requests.RequestException as e:
                logger.error(f"Error fetching from Urban Institute API: {e}")
                raise

        logger.info(f"Total schools fetched: {total_fetched}")

    def load_from_existing_nces_file(self, file_path: Path) -> pd.DataFrame:
        """Load and process an existing NCES file (CSV, RDS reference, etc.)."""
        logger.info(f"Loading existing NCES file: {file_path}")

        if file_path.suffix == ".csv":
            df = pd.read_csv(file_path, low_memory=False)
        elif file_path.suffix == ".parquet":
            df = pd.read_parquet(file_path)
        else:
            raise ValueError(f"Unsupported file format: {file_path.suffix}")

        return self._standardize_columns(df)

    def augment_with_websites(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        Attempt to augment school data with website URLs if not present.

        This searches for common website patterns based on school/district names.
        """
        if "website_url" in df.columns and df["website_url"].notna().sum() > 0:
            logger.info(f"Data already contains {df['website_url'].notna().sum()} website URLs")
            return df

        logger.info("Website URLs not found in data - will need to be scraped or obtained separately")

        # Create placeholder column
        if "website_url" not in df.columns:
            df["website_url"] = None

        return df

    def get_schools_dataframe(self,
                              source: str = "api",
                              year: int = 2022,
                              states: Optional[List[str]] = None,
                              existing_file: Optional[Path] = None) -> pd.DataFrame:
        """
        Get a unified DataFrame of schools from various sources.

        Args:
            source: "api" for Urban Institute, "nces" for direct NCES files,
                   "file" to use existing file
            year: Year of data to fetch
            states: List of state abbreviations to filter
            existing_file: Path to existing file if source="file"
        """
        if source == "file" and existing_file:
            df = self.load_from_existing_nces_file(existing_file)
        elif source == "api":
            # Fetch all batches and concatenate
            dfs = list(self.fetch_from_urban_institute(year=year, states=states))
            if not dfs:
                raise ValueError("No data fetched from API")
            df = pd.concat(dfs, ignore_index=True)
        elif source == "nces":
            year_str = f"{year}-{str(year+1)[-2:]}"
            zip_path = self.download_nces_file(year=year_str)
            df = self.extract_and_process_nces(zip_path)
            if states:
                df = df[df["state"].isin(states)]
        else:
            raise ValueError(f"Unknown source: {source}")

        # Ensure ncessch is string
        df["ncessch"] = df["ncessch"].astype(str)

        # Remove duplicates
        df = df.drop_duplicates(subset=["ncessch"])

        # Augment with websites if needed
        df = self.augment_with_websites(df)

        # Filter to only open schools if status column exists
        if "school_status" in df.columns:
            # Status codes vary: 1, "Open", etc.
            open_values = [1, "1", "Open", "open", "OPEN"]
            df = df[df["school_status"].isin(open_values) | df["school_status"].isna()]

        logger.info(f"Loaded {len(df)} schools")
        return df

    def save_schools_dataframe(self, df: pd.DataFrame, name: str = "schools") -> Path:
        """Save processed schools DataFrame to parquet."""
        output_path = self.data_dir / f"{name}.parquet"
        df.to_parquet(output_path, index=False)
        logger.info(f"Saved {len(df)} schools to {output_path}")
        return output_path


def get_state_school_websites_from_google() -> Dict[str, str]:
    """
    Note: This would require Google Custom Search API to find school websites.
    Left as a stub for potential future enhancement.
    """
    pass


def validate_website_url(url: str) -> Optional[str]:
    """Validate and normalize a website URL."""
    if not url or pd.isna(url):
        return None

    url = str(url).strip()

    # Skip invalid entries
    if url.lower() in ["", "n/a", "na", "none", "null", "-", "."]:
        return None

    # Add protocol if missing
    if not url.startswith(("http://", "https://")):
        url = "http://" + url

    # Basic validation
    if not re.match(r"^https?://[\w\-.]+(\.[\w\-]+)+", url):
        return None

    return url
