# NCES School Social Media Scraper

A robust, resumable web scraper that extracts social media links from US school websites. All data is traceable back to NCES (National Center for Education Statistics) school IDs.

## Features

- **Comprehensive NCES Integration**: Downloads school data directly from NCES Common Core of Data (CCD), including website URLs
- **Robust to Interruptions**: SQLite-based checkpointing allows resumption from any point
- **Async & Concurrent**: High-performance async scraping with configurable rate limiting
- **Social Media Detection**: Extracts links from Facebook, Twitter/X, Instagram, YouTube, LinkedIn, TikTok, and more
- **Traceable Results**: Every social media link is tied to the NCES school ID
- **Multiple Export Formats**: CSV, Parquet, and JSON output

## Installation

```bash
# Clone or navigate to the project
cd scraping-school-websites-sm

# Create virtual environment
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt
```

## Quick Start

### 1. Download NCES School Data

The scraper needs NCES school data with website URLs. Use the provided script:

```bash
# Download all US schools (most recent year)
python scripts/download_nces_with_websites.py --year 2022-23

# Download specific states only
python scripts/download_nces_with_websites.py --year 2022-23 --states TN,CA,NY
```

### 2. Load Schools into Database

```bash
# Load from the downloaded file
python main.py download --source file --file data/nces_schools_202223.csv

# Or download directly via API (note: may not include website URLs)
python main.py download --source api --year 2022 --states TN,CA
```

### 3. Run the Scraper

```bash
# Scrape all loaded schools
python main.py scrape

# Scrape specific states with limits
python main.py scrape --states TN --limit 1000

# Adjust rate limiting
python main.py scrape --rate 10 --concurrent 20
```

### 4. Check Status

```bash
python main.py status
```

### 5. Export Results

```bash
# Export to CSV (long format - one row per social media link)
python main.py export --format csv

# Export to CSV (wide format - one row per school)
python main.py export --format csv --wide

# Export to Parquet
python main.py export --format parquet
```

## CLI Commands

### `download`

Load NCES school data into the scraper database.

```bash
python main.py download [OPTIONS]

Options:
  --source [api|nces|file]  Data source (default: api)
  --year INTEGER            School year (default: 2022)
  --states TEXT             Comma-separated state codes
  --file PATH               Path to existing NCES file
  --add-websites-from PATH  Merge website URLs from another file
```

### `scrape`

Run the social media link scraper.

```bash
python main.py scrape [OPTIONS]

Options:
  --states TEXT       Comma-separated states to scrape
  --limit INTEGER     Maximum schools to scrape
  --batch-size INT    Schools per batch (default: 100)
  --rate FLOAT        Requests per second (default: 5)
  --concurrent INT    Max concurrent requests (default: 10)
```

### `status`

Show current scraping progress and statistics.

```bash
python main.py status
```

### `export`

Export scraped social media links.

```bash
python main.py export [OPTIONS]

Options:
  --format [csv|parquet|json]  Output format (default: csv)
  --output PATH                Custom output path
  --wide                       One row per school (vs. one row per link)
```

### `reset`

Reset scraping state.

```bash
python main.py reset [OPTIONS]

Options:
  --reset-failed   Reset failed schools to pending
  --reset-all      Reset all schools to pending
  --clear-links    Clear all extracted links
```

### `inspect`

Inspect a specific school's data.

```bash
python main.py inspect <NCESSCH>
```

## Data Schema

### Schools Table

| Column | Description |
|--------|-------------|
| ncessch | NCES School ID (primary key) |
| school_name | School name |
| lea_name | Local Education Agency (district) |
| state | State abbreviation |
| city | City |
| website_url | School website URL |
| phone | Phone number |
| school_level | Primary, Middle, High, etc. |
| school_type | Regular, Charter, etc. |
| enrollment | Student enrollment |
| latitude | Geographic latitude |
| longitude | Geographic longitude |

### Social Media Links Table

| Column | Description |
|--------|-------------|
| ncessch | NCES School ID (foreign key) |
| platform | Social media platform (facebook, twitter, etc.) |
| url | Full social media URL |
| link_text | Anchor text if available |
| found_in_href | Whether found in href (vs. page text) |

## Handling Interruptions

The scraper is designed to be robust to interruptions:

1. **Automatic Checkpointing**: Progress is saved to SQLite every 5 minutes and after each batch
2. **Resume Capability**: Simply re-run `python main.py scrape` to continue from where you left off
3. **Graceful Shutdown**: Press Ctrl+C to stop gracefully; progress will be saved
4. **Stale Record Recovery**: Schools stuck "in_progress" for >30 minutes are automatically reset

## Configuration

Edit `src/config.py` to customize:

- Rate limiting and concurrency settings
- Social media platform patterns
- Timeout and retry settings
- Output formats

## Project Structure

```
scraping-school-websites-sm/
├── main.py                 # CLI entry point
├── requirements.txt        # Python dependencies
├── src/
│   ├── config.py          # Configuration settings
│   ├── database.py        # SQLite database operations
│   ├── nces_downloader.py # NCES data downloading
│   ├── scraper.py         # Async web scraper
│   └── social_media_extractor.py  # Link extraction
├── scripts/
│   └── download_nces_with_websites.py  # Direct NCES download
├── data/                  # Output data files
├── checkpoints/           # SQLite database
└── logs/                  # Log files
```

## Performance Tips

1. **Start Small**: Test with `--limit 100` first to verify setup
2. **Respect Rate Limits**: Default 5 req/sec is conservative; increase carefully
3. **Use State Filtering**: Process states in batches for large-scale runs
4. **Monitor Progress**: Use `python main.py status` to track progress
5. **Resume After Errors**: Failed schools are retried automatically on subsequent runs

## Example Workflow

```bash
# 1. Setup
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt

# 2. Download NCES data for target states
python scripts/download_nces_with_websites.py --year 2022-23 --states TN,CA,TX,NY,FL

# 3. Load into database
python main.py download --source file --file data/nces_schools_202223_TN_CA_TX_NY_FL.csv

# 4. Check loaded schools
python main.py status

# 5. Run scraper (can be interrupted and resumed)
python main.py scrape --batch-size 200 --rate 10

# 6. Check progress periodically
python main.py status

# 7. Export final results
python main.py export --format csv --wide
python main.py export --format parquet
```

## Output Example

The wide-format export produces a CSV/Parquet with columns like:

```
ncessch,school_name,lea_name,state,city,website_url,enrollment,social_facebook,social_twitter,social_instagram,social_youtube
470000100477,Alpha Elementary,Hamblen County,TN,Morristown,http://...,624,https://facebook.com/...,https://twitter.com/...,,...
```

## Notes

- The scraper identifies itself with a clear User-Agent string
- Rate limiting is enforced to be respectful to school servers
- Some schools may have multiple social media accounts per platform
- Schools without websites are marked as "no_website" and skipped
