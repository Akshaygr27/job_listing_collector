import csv
from datetime import datetime
import hashlib
import json
from pathlib import Path
from urllib.parse import urljoin
from playwright.sync_api import Error as PlaywrightError, Page, sync_playwright


DEFAULT_CONFIG: dict = {
    "url": "",
    "nav_selector": "",
    "job_card_selector": ".job-card, .job-listing, article.job",
    "title_selector": ".job-title, h2, h3",
    "company_selector": ".company, .company-name",
    "location_selector": ".location, .job-location",
    "experience_selector": ".experience, .exp-req",
    "posted_date_selector": ".posted, .posted-date, time",
    "summary_selector": ".job-summary, .description, p",
    "url_selector": "a.apply-link, a[href]",
    "next_button_selector": "button:has-text('Next'), a:has-text('Next'), .next-page",
    "load_more_selector": "button:has-text('Load More'), .load-more",
    "max_pages": 5,
    "scroll_steps": 3,
    "csv_output": "jobs.csv",
    "json_output": "jobs.json",
    "seen_store": "seen_jobs.json",
}


def load_config(config_path: Path | None) -> dict:
    """Load JSON portal configuration merged with defaults."""
    merged = dict(DEFAULT_CONFIG)
    if config_path and config_path.exists():
        data = json.loads(config_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            merged.update(data)
    return merged


def first_text(container, selector: str) -> str:
    """Return cleaned text for the first matching element inside container."""
    if not selector:
        return ""
    for sel in [s.strip() for s in selector.split(",") if s.strip()]:
        try:
            el = container.locator(sel).first
            if el.count() > 0:
                txt = " ".join((el.inner_text() or "").split())
                if txt:
                    return txt
        except PlaywrightError:
            continue
    return ""


def first_href(container, selector: str, base_url: str) -> str:
    """Return resolved application URL from the first matching anchor element."""
    for sel in [s.strip() for s in selector.split(",") if s.strip()] + ["a[href]"]:
        try:
            el = container.locator(sel).first
            if el.count() > 0:
                href = (el.get_attribute("href") or "").strip()
                if href:
                    return urljoin(base_url, href)
        except PlaywrightError:
            continue
    return base_url


def make_job_fingerprint(job: dict) -> str:
    """Build a deterministic hash key to deduplicate identical job listings."""
    raw_key = "|".join(
        [
            job.get("Job Title", "").strip().lower(),
            job.get("Company", "").strip().lower(),
            job.get("Location", "").strip().lower(),
            job.get("Application URL", "").strip().lower(),
        ]
    )
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def load_seen_hashes(seen_path: Path) -> set[str]:
    """Load previously recorded job fingerprints from JSON."""
    if not seen_path.exists():
        return set()
    try:
        data = json.loads(seen_path.read_text(encoding="utf-8"))
        return set(data) if isinstance(data, list) else set()
    except (json.JSONDecodeError, OSError):
        return set()


def save_seen_hashes(seen_path: Path, hashes: set[str]) -> None:
    """Persist seen job fingerprints to JSON."""
    seen_path.parent.mkdir(parents=True, exist_ok=True)
    seen_path.write_text(json.dumps(sorted(hashes), indent=2), encoding="utf-8")


def extract_cards_from_page(page: Page, config: dict) -> list[dict]:
    """Extract structured job dictionaries from all visible job cards on the current view."""
    card_sel = config.get("job_card_selector", ".job-card")
    cards = page.locator(card_sel)
    count = cards.count()
    page_url = page.url
    collected: list[dict] = []

    for i in range(count):
        card = cards.nth(i)
        title = first_text(card, config.get("title_selector", ""))
        company = first_text(card, config.get("company_selector", ""))
        location = first_text(card, config.get("location_selector", ""))
        experience = first_text(card, config.get("experience_selector", "")) or "Not specified"
        posted_date = first_text(card, config.get("posted_date_selector", "")) or "Not specified"
        summary = first_text(card, config.get("summary_selector", ""))
        app_url = first_href(card, config.get("url_selector", "a[href]"), page_url)

        if not title and not company:
            continue

        collected.append(
            {
                "Job Title": title,
                "Company": company,
                "Location": location,
                "Experience": experience,
                "Posted Date": posted_date,
                "Summary": summary,
                "Application URL": app_url,
                "Collected At": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
        )

    return collected


def matches_filters(job: dict, title_filter: str, location_filter: str) -> bool:
    """Check whether a job passes optional case-insensitive title and location filters."""
    if title_filter:
        if title_filter.lower() not in job.get("Job Title", "").lower():
            return False
    if location_filter:
        if location_filter.lower() not in job.get("Location", "").lower():
            return False
    return True


def collect_jobs(
    url: str,
    config: dict,
    title_filter: str = "",
    location_filter: str = "",
    only_new: bool = False,
    headless: bool = True,
) -> tuple[list[dict], list[dict]]:
    """
    Crawl job listings across pagination and/or scrolling, filter, deduplicate,
    and return (all_unique_filtered_jobs, newly_discovered_jobs).
    """
    seen_path = Path(config.get("seen_store", "seen_jobs.json"))
    previously_seen = load_seen_hashes(seen_path)
    run_seen_hashes: set[str] = set()

    max_pages = int(config.get("max_pages", 5))
    scroll_steps = int(config.get("scroll_steps", 3))
    nav_selector = str(config.get("nav_selector", "")).strip()
    next_selector = str(config.get("next_button_selector", "")).strip()
    load_more_selector = str(config.get("load_more_selector", "")).strip()

    all_unique_jobs: list[dict] = []
    newly_discovered_jobs: list[dict] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)
        page = browser.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=20000)

        if nav_selector:
            nav_el = page.locator(nav_selector).first
            if nav_el.count() > 0 and nav_el.is_visible():
                nav_el.click()
                page.wait_for_timeout(400)

        for page_num in range(1, max_pages + 1):
            # Trigger infinite scroll / 'Load More' dynamic items on current page
            for _ in range(max(0, scroll_steps)):
                prev_cards = page.locator(config.get("job_card_selector", ".job-card")).count()
                page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                page.wait_for_timeout(500)

                if load_more_selector:
                    btn = page.locator(load_more_selector).first
                    if btn.count() > 0 and btn.is_visible() and btn.is_enabled():
                        try:
                            btn.click(timeout=2000)
                            page.wait_for_timeout(600)
                        except PlaywrightError:
                            pass

                new_cards = page.locator(config.get("job_card_selector", ".job-card")).count()
                if new_cards == prev_cards:
                    break

            raw_jobs = extract_cards_from_page(page, config)
            for job in raw_jobs:
                if not matches_filters(job, title_filter=title_filter, location_filter=location_filter):
                    continue

                fp = make_job_fingerprint(job)
                if fp in run_seen_hashes:
                    continue
                run_seen_hashes.add(fp)
                all_unique_jobs.append(job)

                if fp not in previously_seen:
                    newly_discovered_jobs.append(job)
                    previously_seen.add(fp)

            # Advance to next page if available
            if page_num < max_pages and next_selector:
                next_btn = page.locator(next_selector).first
                if next_btn.count() > 0 and next_btn.is_visible() and next_btn.is_enabled():
                    before_html = page.locator(config.get("job_card_selector", ".job-card")).first.inner_text() if page.locator(config.get("job_card_selector", ".job-card")).count() > 0 else ""
                    try:
                        next_btn.click(timeout=3000)
                        page.wait_for_timeout(600)
                        after_html = page.locator(config.get("job_card_selector", ".job-card")).first.inner_text() if page.locator(config.get("job_card_selector", ".job-card")).count() > 0 else ""
                        if before_html == after_html:
                            break
                    except PlaywrightError:
                        break
                else:
                    break
            else:
                break

        browser.close()

    save_seen_hashes(seen_path, previously_seen)
    return all_unique_jobs, newly_discovered_jobs


def save_outputs(jobs: list[dict], csv_path: Path, json_path: Path) -> None:
    """Save collected jobs to CSV and JSON files."""
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.parent.mkdir(parents=True, exist_ok=True)

    fieldnames = [
        "Job Title",
        "Company",
        "Location",
        "Experience",
        "Posted Date",
        "Summary",
        "Application URL",
        "Collected At",
    ]
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(jobs)

    json_path.write_text(json.dumps(jobs, indent=2, ensure_ascii=False), encoding="utf-8")


def print_summary_table(jobs: list[dict], heading: str) -> None:
    """Display collected jobs and summary counts cleanly in the terminal."""
    print(f"\n=== {heading} (Total: {len(jobs)}) ===")
    if not jobs:
        print("No matching jobs found.")
        return

    cols = ["Job Title", "Company", "Location", "Experience"]
    widths = {c: max(len(c), max(len(str(row.get(c, ""))) for row in jobs)) for c in cols}
    header = "  ".join(f"{c:<{widths[c]}}" for c in cols)
    rule = "-" * len(header)
    print(header)
    print(rule)
    for row in jobs:
        print("  ".join(f"{str(row.get(c, '')):<{widths[c]}}" for c in cols))
    print(rule)


def main() -> None:
    cfg_raw = input("Enter JSON config path (press Enter for 'job_portal_config.json'): ").strip().strip('"').strip("'")
    cfg_path = Path(cfg_raw) if cfg_raw else Path("job_portal_config.json")
    config = load_config(cfg_path if cfg_path.exists() else None)

    url = input(f"Enter job portal URL (press Enter for '{config.get('url', '')}'): ").strip() or str(config.get("url", "")).strip()
    if not url:
        print("Error: No job portal URL provided.")
        return

    title_filter = input("Filter by job title keyword (press Enter for all): ").strip()
    location_filter = input("Filter by location keyword (press Enter for all): ").strip()
    new_only_raw = input("Save/show only newly discovered jobs since last run? (y/n, default n): ").strip().lower()
    only_new = new_only_raw == "y"

    all_jobs, new_jobs = collect_jobs(
        url=url,
        config=config,
        title_filter=title_filter,
        location_filter=location_filter,
        only_new=only_new,
        headless=True,
    )

    jobs_to_save = new_jobs if only_new else all_jobs
    csv_path = Path(config.get("csv_output", "jobs.csv"))
    json_path = Path(config.get("json_output", "jobs.json"))
    save_outputs(jobs_to_save, csv_path=csv_path, json_path=json_path)

    print_summary_table(all_jobs, "Unique Matching Jobs Collected")
    print(f"Newly Discovered Jobs Since Previous Run : {len(new_jobs)}")
    print(f"CSV Saved                                : {csv_path.resolve()}")
    print(f"JSON Saved                               : {json_path.resolve()}")


if __name__ == "__main__":
    main()