#!/usr/bin/env python3
"""
update_zenodo_seed.py
---------------------
Fetches the current R2 Zenodo community records (including stats)
and updates the ZENODO_SEED array and snapshot dates in r2d2/index.html.

Run manually:
    python scripts/update_zenodo_seed.py

Or automatically via GitHub Actions (.github/workflows/update-zenodo.yml).
"""

import json
import re
import sys
from datetime import date
from pathlib import Path

try:
    import requests
except ImportError:
    sys.exit("Missing dependency: pip install requests")

# ── Config ──────────────────────────────────────────────────────────────────
COMMUNITY     = "r2"
API_BASE      = "https://zenodo.org/api"
INDEX_HTML    = Path(__file__).parent.parent / "index.html"
PAGE_SIZE     = 25
REQUEST_TIMEOUT = 30  # seconds


# ── Fetch ────────────────────────────────────────────────────────────────────
def fetch_community_records() -> list[dict]:
    """Fetch all records from the Zenodo community, paginating if needed."""
    records = []
    page = 1

    while True:
        url = f"{API_BASE}/communities/{COMMUNITY}/records"
        params = {"size": PAGE_SIZE, "sort": "newest", "page": page}
        print(f"  GET {url}  page={page} …", end=" ", flush=True)

        resp = requests.get(url, params=params, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        data = resp.json()

        hits = data.get("hits", {}).get("hits", [])
        total_raw = data.get("hits", {}).get("total", 0)
        total = total_raw.get("value", total_raw) if isinstance(total_raw, dict) else total_raw

        print(f"{len(hits)} records (total={total})")
        records.extend(hits)

        if not hits or len(records) >= total:
            break
        page += 1

    return records


# ── Parse ────────────────────────────────────────────────────────────────────
def _resource_type(metadata: dict) -> str:
    rt = metadata.get("resource_type", {})
    title = rt.get("title") or rt.get("type", "Other")
    return str(title).capitalize()


def _creators(metadata: dict) -> tuple[str, list[dict]]:
    """Return (authors_string, authorsList)."""
    creators = metadata.get("creators", [])
    authors_list = []
    for c in creators:
        name  = c.get("name", "").strip()
        orcid = (c.get("orcid") or "").strip()
        if name:
            authors_list.append({"name": name, "orcid": orcid})
    authors_str = ", ".join(a["name"] for a in authors_list)
    return authors_str, authors_list


def _stats(record: dict) -> tuple[int, int]:
    s = record.get("stats", {})
    views     = s.get("unique_views",     s.get("views",     0)) or 0
    downloads = s.get("unique_downloads", s.get("downloads", 0)) or 0
    return int(views), int(downloads)


def parse_record(rec: dict) -> dict:
    meta = rec.get("metadata", {})
    doi  = rec.get("doi") or meta.get("doi") or ""

    pub_date = meta.get("publication_date") or rec.get("created", "")[:10]
    year     = int(pub_date[:4]) if pub_date and pub_date[:4].isdigit() else None

    views, downloads = _stats(rec)
    authors_str, authors_list = _creators(meta)

    rec_id = rec.get("id")
    html_link = (rec.get("links") or {}).get("html") or f"https://zenodo.org/records/{rec_id}"

    return {
        "id":               rec_id,
        "doi":              doi,
        "title":            meta.get("title", ""),
        "year":             year,
        "datePublished":    pub_date,
        "resource_type":    _resource_type(meta),
        "links_html":       html_link,
        "stats_views":      views,
        "stats_downloads":  downloads,
        "authors":          authors_str,
        "authorsList":      authors_list,
        "oaCites":          None,
        "dcCites":          None,
        "countsByYear":     None,
        "bskyCount":        None,
    }


# ── Patch HTML ───────────────────────────────────────────────────────────────
def patch_html(records: list[dict], snapshot_date: str) -> None:
    if not INDEX_HTML.exists():
        sys.exit(f"ERROR: {INDEX_HTML} not found. Run from repo root.")

    html = INDEX_HTML.read_text(encoding="utf-8")
    seed_json = json.dumps(records, ensure_ascii=False, separators=(",", ":"))

    # 1. Replace ZENODO_SEED array
    html, n = re.subn(
        r"var ZENODO_SEED = \[.*?\];",
        f"var ZENODO_SEED = {seed_json};",
        html,
        flags=re.DOTALL,
    )
    if n == 0:
        sys.exit("ERROR: Could not find 'var ZENODO_SEED = [...]' in index.html")
    print(f"  Replaced ZENODO_SEED ({len(records)} records)")

    # 2. Update all snapshot date occurrences
    patterns = [
        (r"Snapshot: \d{4}-\d{2}-\d{2}",             f"Snapshot: {snapshot_date}"),
        (r"snapshot \(\d{4}-\d{2}-\d{2}\)",           f"snapshot ({snapshot_date})"),
        (r"snapshot \d{4}-\d{2}-\d{2} ·",             f"snapshot {snapshot_date} ·"),
        (r"<strong>\d{4}-\d{2}-\d{2}</strong>",        f"<strong>{snapshot_date}</strong>"),
        (r"ZENODO SEED DATA \(fetched \d{4}-\d{2}-\d{2}\)", f"ZENODO SEED DATA (fetched {snapshot_date})"),
    ]
    for pattern, replacement in patterns:
        html, n = re.subn(pattern, replacement, html)
        if n:
            print(f"  Updated date pattern '{pattern}' ({n}×)")

    INDEX_HTML.write_text(html, encoding="utf-8")
    print(f"  Wrote {INDEX_HTML}")


# ── Main ─────────────────────────────────────────────────────────────────────
def main() -> None:
    today = date.today().isoformat()
    print(f"=== Zenodo snapshot update — {today} ===")

    print("Fetching records from Zenodo …")
    raw = fetch_community_records()
    print(f"  → {len(raw)} records fetched")

    records = [parse_record(r) for r in raw]

    print("Patching index.html …")
    patch_html(records, today)

    print("Done.")


if __name__ == "__main__":
    main()
