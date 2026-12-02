#!/usr/bin/env python3
"""
Enrich r2d2's submissions.json with the additional per-submission info the
mirror site keeps, which lives in the editors' Google Sheet (the same public
CSV the mirror reads — no credentials needed).

For each submission it adds:
  firstAuthor, handlingEditor, field, preprint, reviewersAccepted,
  finishedReviews, stage, publishedDoi

Rows are matched by published DOI first, then by submission date. Missing
fields are left blank rather than overwritten.

Run:  py -3 scripts/enrich_submissions.py
"""

import json
import os
import re
import csv
import io
import datetime
import urllib.request

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SUBS_PATH = os.path.join(REPO, "submissions.json")

SHEET_ID = "1aayvi3FR25suhT_DNPQXsef6YObErgIF1iGP6OS1R-w"
SHEET_TAB = "Submissions"
SHEET_CSV_URL = ("https://docs.google.com/spreadsheets/d/%s/gviz/tq"
                 "?tqx=out:csv&sheet=%s" % (SHEET_ID, SHEET_TAB))

# Extra columns to pull from the sheet into each submission.
EXTRA_FIELDS = [
    ("firstAuthor", "First Author"),
    ("handlingEditor", "Handling Editor"),
    ("field", "Field"),
    ("preprint", "Preprint"),
    ("reviewersAccepted", "Reviewers Accepted"),
    ("finishedReviews", "Finished Reviews"),
    ("stage", "Stage"),
]


def _get(url):
    req = urllib.request.Request(url, headers={
        "User-Agent": "r2d2-enrich-bot/1.0 (+https://github.com/LukasRoeseler/r2d2)"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8")


def bare(doi):
    return re.sub(r"^https?://(doi\.org/)?", "", (doi or "").strip()).rstrip("/")


def parse_date(raw):
    try:
        return datetime.datetime.strptime((raw or "").strip(),
                                          "%d.%m.%Y").date().isoformat()
    except ValueError:
        return (raw or "").strip()


def load_sheet_rows():
    try:
        text = _get(SHEET_CSV_URL)
    except Exception as e:  # noqa: BLE001
        print("  sheet fetch failed: %s" % e, file=os.sys.stderr)
        return []
    return list(csv.DictReader(io.StringIO(text)))


def main():
    if not os.path.exists(SUBS_PATH):
        print("No submissions.json; nothing to enrich.", file=os.sys.stderr)
        return

    with open(SUBS_PATH, encoding="utf-8") as fh:
        payload = json.load(fh)
    subs = payload.get("submissions") or []

    rows = load_sheet_rows()
    if not rows:
        print("No sheet rows; leaving submissions.json unchanged.")
        return

    # Index sheet rows by published DOI and by submission date.
    by_doi, by_date = {}, {}
    for row in rows:
        d = parse_date(row.get("Submission Date"))
        if re.match(r"\d{4}-\d{2}-\d{2}$", d):
            by_date[d] = row
        doi = bare(row.get("Published DOI"))
        if doi:
            by_doi[doi] = row

    matched = 0
    for s in subs:
        row = by_doi.get(bare(s.get("doi"))) or by_date.get(s.get("dateSubmitted"))
        if not row:
            continue
        matched += 1
        for key, col in EXTRA_FIELDS:
            val = (row.get(col) or "").strip()
            if val and not s.get(key):
                s[key] = val
        doi = bare(row.get("Published DOI"))
        if doi and not s.get("publishedDoi"):
            s["publishedDoi"] = doi

    print("Enriched %d of %d submissions from the sheet." % (matched, len(subs)))

    new_content = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    with open(SUBS_PATH, encoding="utf-8") as fh:
        old = fh.read()
    if new_content != old:
        with open(SUBS_PATH, "w", encoding="utf-8") as fh:
            fh.write(new_content)
        print("Wrote enriched submissions.json.")
    else:
        print("submissions.json unchanged.")


if __name__ == "__main__":
    main()
