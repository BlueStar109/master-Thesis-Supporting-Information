"""
Download files from "Restriction report (and annexes)" column in the
registry-of-restriction-intentions-until-outcome-export.csv file.

Usage:
    - Set PRIORITY_ONLY = True  to download only keyword-matched files first
    - Set PRIORITY_ONLY = False to download all the remaining (non-keyword) files

Requirements:
    pip install pandas requests
"""

import pandas as pd
import requests
import os
import re
import time
import random
from pathlib import Path

# ── Configuration ─────────────────────────────────────────────────────────────
CSV_FILE      = "registry-of-restriction-intentions-until-outcome-export.csv"
OUTPUT_FOLDER = "restriction_reports"
FAILED_LOG    = "failed_restriction_downloads.txt"
DELAY_MIN     = 2
DELAY_MAX     = 5

# Set to True  → only download keyword-matched (environment/biodiversity) files
# Set to False → only download the remaining (non-keyword) files
PRIORITY_ONLY = False
# ──────────────────────────────────────────────────────────────────────────────

# Keyword pattern — matches environment/environmental, biodiversity,
# ecosystem/ecosystems, ecological, ecology
KEYWORD_PATTERN = re.compile(
    r'environ\w*|biodiversit\w*|ecosystem\w*|ecolog\w*',
    re.IGNORECASE
)

# Columns to scan for keywords
KEYWORD_SCAN_COLS = [
    'Substance name',
    'Details on the scope of restriction',
    'Reason for restriction',
    'Remarks',
    'Reason for withdrawal',
    'Further substance information',
]

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36 Edg/121.0.0.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:123.0) Gecko/20100101 Firefox/123.0",
]

URL_COL = 'Restriction report (and  annexes)'


# ── Helpers ───────────────────────────────────────────────────────────────────

def make_session() -> requests.Session:
    session = requests.Session()
    session.headers.update({
        "User-Agent": random.choice(USER_AGENTS),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "en-GB,en;q=0.9",
        "Accept-Encoding": "gzip, deflate, br",
        "Connection": "keep-alive",
        "Upgrade-Insecure-Requests": "1",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Sec-Fetch-User": "?1",
        "Cache-Control": "max-age=0",
        "Referer": "https://echa.europa.eu/registry-of-restriction-intentions",
    })
    return session


def split_urls(val) -> list:
    if pd.isna(val) or str(val).strip() == '':
        return []
    return [u.strip().rstrip('"') for u in re.findall(r'https?://[^\s"]+', str(val)) if u.strip()]


def row_matches_keywords(row, scan_cols: list) -> bool:
    for col in scan_cols:
        val = row.get(col, '')
        if pd.notna(val) and KEYWORD_PATTERN.search(str(val)):
            return True
    return False


def sanitize_filename(name: str) -> str:
    return re.sub(r'[\\/*?:"<>|]', "", name).strip()[:80]


def guess_extension(response: requests.Response, url: str) -> str:
    ct = response.headers.get("Content-Type", "")
    if "pdf"  in ct: return ".pdf"
    if "zip"  in ct: return ".zip"
    if "word" in ct or "docx" in ct: return ".docx"
    if "html" in ct: return ".html"
    last = url.split("?")[0].split("/")[-1]
    if "." in last:
        return "." + last.split(".")[-1]
    return ".pdf"


def download_file(url: str, dest_path: str, session: requests.Session) -> bool:
    try:
        response = session.get(url, timeout=30, stream=True, allow_redirects=True)
        response.raise_for_status()

        ext        = guess_extension(response, url)
        final_path = dest_path + ext

        if os.path.exists(final_path):
            print(f"    ⏭  Already exists, skipping.")
            return True

        with open(final_path, "wb") as f:
            for chunk in response.iter_content(chunk_size=8192):
                f.write(chunk)

        size_kb = os.path.getsize(final_path) / 1024
        print(f"    ✅  {os.path.basename(final_path)}  ({size_kb:.0f} KB)")
        return True

    except requests.exceptions.HTTPError as e:
        print(f"    ❌  HTTP {e.response.status_code}: {url}")
    except requests.exceptions.ConnectionError:
        print(f"    ❌  Connection error: {url}")
    except requests.exceptions.Timeout:
        print(f"    ❌  Timeout: {url}")
    except Exception as e:
        print(f"    ❌  Error {e}: {url}")
    return False


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    if not os.path.exists(CSV_FILE):
        print(f"ERROR: '{CSV_FILE}' not found. Place it in the same folder as this script.")
        return

    mode_label = "PRIORITY (keyword-matched)" if PRIORITY_ONLY else "REMAINING (non-keyword)"
    print(f"Mode: {mode_label}")
    print(f"Reading {CSV_FILE} ...")

    df = pd.read_csv(CSV_FILE, sep='\t', skiprows=19, encoding='utf-8-sig',
                     quotechar='"', on_bad_lines='skip')
    df = df.drop(columns=[c for c in df.columns if c.startswith('Unnamed')], errors='ignore')
    print(f"  Loaded {len(df)} rows, {len(df.columns)} columns.")

    if URL_COL not in df.columns:
        print(f"ERROR: Column '{URL_COL}' not found.")
        return

    # ── Build download list ────────────────────────────────────────────────────
    to_download = []
    seen_urls   = set()

    for _, row in df.iterrows():
        urls = split_urls(row.get(URL_COL))
        if not urls:
            continue

        matches   = row_matches_keywords(row, KEYWORD_SCAN_COLS)
        substance = str(row.get('Substance name', 'unknown')).strip()
        status    = str(row.get('Status', '')).strip()

        # Include row based on mode
        if PRIORITY_ONLY and not matches:
            continue
        if not PRIORITY_ONLY and matches:
            continue

        for url in urls:
            if url in seen_urls:
                continue
            seen_urls.add(url)
            uuid     = url.rstrip("/").split("/")[-1]
            filename = sanitize_filename(f"{substance}__{uuid}")
            to_download.append((substance, status, url, filename))

    subfolder = "environment_biodiversity" if PRIORITY_ONLY else "other"
    print(f"\n  Files to download: {len(to_download)}")
    print(f"  Saving to:         {OUTPUT_FOLDER}/{subfolder}/\n")

    Path(os.path.join(OUTPUT_FOLDER, subfolder)).mkdir(parents=True, exist_ok=True)

    # ── Connect ────────────────────────────────────────────────────────────────
    print("Connecting to ECHA...")
    session = make_session()
    try:
        session.get("https://echa.europa.eu", timeout=15)
        print("Connected. Starting downloads...\n")
    except Exception:
        print("Could not reach ECHA homepage, trying anyway...\n")

    success        = 0
    failed         = 0
    failed_entries = []
    total          = len(to_download)

    for i, (substance, status, url, filename) in enumerate(to_download, start=1):
        print(f"[{i}/{total}] {substance[:55]}...")

        if i % 10 == 0:
            session.headers.update({"User-Agent": random.choice(USER_AGENTS)})

        dest = os.path.join(OUTPUT_FOLDER, subfolder, filename)
        ok   = download_file(url, dest, session)

        if ok:
            success += 1
        else:
            failed += 1
            failed_entries.append((substance, status, url, subfolder))

        time.sleep(random.uniform(DELAY_MIN, DELAY_MAX))

    # ── Save failed log ────────────────────────────────────────────────────────
    if failed_entries:
        with open(FAILED_LOG, "w", encoding="utf-8") as f:
            f.write("# Failed restriction report downloads\n")
            f.write("# Format: substance | status | url | subfolder\n")
            for substance, status, url, sf in failed_entries:
                f.write(f"{substance} | {status} | {url} | {sf}\n")
        print(f"\n⚠️  Failed URLs saved to '{FAILED_LOG}' — run retry_failed_restriction_downloads.py to retry.")

    # ── Summary ───────────────────────────────────────────────────────────────
    print(f"\n{'='*60}")
    print(f"Done!  ✅ {success} downloaded   ❌ {failed} failed")
    print(f"Files saved to: {os.path.abspath(os.path.join(OUTPUT_FOLDER, subfolder))}/")


if __name__ == "__main__":
    main()
