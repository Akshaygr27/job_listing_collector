# Job Listing Collector

A Python browser-automation utility built with Playwright that navigates job portals, handles dynamic scrolling/pagination, extracts structured job details, deduplicates listings, applies title/location filters, and exports results to CSV and JSON.

## Features

- **Pagination & Dynamic Loading:** Navigates multi-page listings and triggers scroll or "Load More" dynamic content up to a configured page limit.
- **Structured Job Extraction:** Collects `Job Title`, `Company`, `Location`, `Experience`, `Posted Date`, `Summary`, `Application URL`, and `Collected At` timestamp.
- **Filtering & Deduplication:** Supports case-insensitive title and location filtering, removes duplicate listings via SHA-256 fingerprinting, and tracks previously seen jobs in `seen_jobs.json` to isolate newly discovered roles on repeat runs.
- **CSV & JSON Export:** Saves collected or newly discovered listings to `jobs.csv` and `jobs.json` and displays a formatted terminal summary.

## Tech Stack

- **Python 3** (`pathlib`, `json`, `csv`, `hashlib`, `urllib.parse`, `datetime`)
- **Playwright** (`playwright.sync_api`)

## Getting Started

### Prerequisites

- Python 3.9 or higher with `playwright` installed and the Chromium browser binary downloaded.

### Installation & Usage

1. Clone or download the repository and install dependencies:

   ```bash
   git clone <your-repo-url>
   cd <your-repo-folder>
   pip install playwright
   playwright install chromium

2. Run 

    python job_listing_collector.py