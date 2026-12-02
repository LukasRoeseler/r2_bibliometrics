#!/usr/bin/env python3
"""
Generate authors.json and reviewers.json for the R2D2 dashboard.

Authors
  Collected from OpenAlex by the published DOIs in publications.json
  (works without OJS access). This is the fallback source used while the
  OJS API is unreachable; the weekly OJS workflow (fetch_ojs_stats.py) writes
  the same file with more accurate countries when OJS is available.

Reviewers
  Collected from the R2 review reports in the Zenodo community
  (resource_type subtype 'peerreview'). The reviewers are the report
  creators, minus the journal's management team (who compile the reports
  and are listed on every one of them).

Both get a best-effort country (resolved via the OpenAlex author endpoint
keyed on ORCID) and a name-based gender. Writes authors.json and
reviewers.json next to this script.

Run:  py -3 scripts/generate_people_data.py
"""

import json
import os
import re
import time
import datetime
import urllib.request
import urllib.parse

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

ZENODO_COMMUNITY = "r2"
OPENALEX_WORKS = "https://api.openalex.org/works"
OPENALEX_AUTHORS = "https://api.openalex.org/authors"
ZENODO_API = "https://zenodo.org/api/communities/%s/records" % ZENODO_COMMUNITY

HEADERS = {"User-Agent": "r2d2-people-bot/1.0 (+https://github.com/LukasRoeseler/r2d2)"}


# --------------------------------------------------------------------------
# First-name gender inference. Gender is inferred from the given (first)
# name only — it is a heuristic and never authoritative. Names we cannot
# match are left as "unknown". The list covers the names seen in the current
# data plus common European/US given names.
# --------------------------------------------------------------------------
FEMALE_NAMES = set("""
anna anne ann susanne miriam kira victoria claudia lydia christina
matilda elen elena lena irene sophie emilia riva rossana
brynja susanna susan caroline carolin ellen laura rebecca
julia katharina maria marie sara sarah emma lea lisa hanna hannah
katrin katja nina eva ingrid petra
silvia elke barbara sabine andrea cornelia bettina doris gisela
heike karin monika renate sigrid ulrike birgit daniela
gabriele martina simone astrid brigitte christine dorothea
waltraud hildegard isabel lorna heather annabelle
""".split())

MALE_NAMES = set("""
lukas lucas michael samuel robert robbie rob clark kay robin johannes
patrick allen felix colin magnus james edward bartlett
florian florian florin dhruv haining joao pedro
rivers moritz jan thomas peter paul frank steffen daniel
christoph andreas markus stefan matthias martin tim maximilian
jacob heinrich christian wolfgang klaus reinhard dieter norbert uwe
jens ralf volker brian david john william richard charles mark
joseph anthony matthew kenneth ross robbie samuel
""".split())


def infer_gender(name):
    """Return 'female' / 'male' / 'unknown' from a person's name."""
    if not name:
        return "unknown"
    # Names are 'Last, First' (Zenodo) or 'First Last' (OpenAlex).
    if "," in name:
        first = name.split(",", 1)[1].strip()
    else:
        first = name.split()[0].strip()
    first = first.split()[0].strip().lower()
    first = re.sub(r"[^a-z]", "", first)
    if first in FEMALE_NAMES:
        return "female"
    if first in MALE_NAMES:
        return "male"
    return "unknown"


# --------------------------------------------------------------------------
# Country resolution via OpenAlex author endpoint (keyed on ORCID).
# --------------------------------------------------------------------------
_country_cache = {}


def _get(url):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def author_country(orcid):
    """Best-effort ISO alpha-2 country for an ORCID, via OpenAlex.
    Returns '' if not resolvable."""
    if not orcid:
        return ""
    if orcid in _country_cache:
        return _country_cache[orcid]
    country = ""
    try:
        data = _get(OPENALEX_AUTHORS + "?" + urllib.parse.urlencode(
            {"filter": "orcid:%s" % orcid, "per-page": 1}))
        results = data.get("results") or []
        if results:
            insts = results[0].get("last_known_institutions") or []
            for i in insts:
                cc = (i.get("country_code") or "").upper()
                if len(cc) == 2:
                    country = cc
                    break
    except Exception as e:  # noqa: BLE001
        print("  country lookup failed for %s: %s" % (orcid, e), file=os.sys.stderr)
    _country_cache[orcid] = country
    time.sleep(0.15)
    return country


# --------------------------------------------------------------------------
# Collect authors from OpenAlex (by DOI).
# --------------------------------------------------------------------------
def collect_authors():
    pubs_path = os.path.join(REPO, "publications.json")
    if not os.path.exists(pubs_path):
        print("No publications.json; skipping authors.", file=os.sys.stderr)
        return {}
    with open(pubs_path, encoding="utf-8") as fh:
        pubs = json.load(fh)
    authors = {}
    for pub in pubs:
        doi = pub.get("doi")
        if not doi:
            continue
        data = _get(OPENALEX_WORKS + "?" + urllib.parse.urlencode(
            {"filter": "doi:%s" % doi, "per-page": 1}))
        for work in (data.get("results") or []):
            for a in (work.get("authorships") or []):
                au = a.get("author") or {}
                name = au.get("display_name") or ""
                orcid = (au.get("orcid") or "").replace("https://orcid.org/", "")
                if not name:
                    continue
                key = orcid or name
                if key in authors:
                    continue
                authors[key] = {
                    "name": name,
                    "orcid": orcid or "",
                    "country": author_country(orcid),
                }
                print("  author: %-40s %s" % (name, orcid or ""))
    return authors


# --------------------------------------------------------------------------
# Collect reviewers from the Zenodo review reports.
# --------------------------------------------------------------------------
def normalize_name(name):
    """Canonicalise a person name to 'surname, given' (lowercased, umlauts
    flattened) so names from different sources (CSV 'First Last' vs Zenodo
    'Last, First') compare equal."""
    if not name:
        return ""
    name = re.sub(r"\s+", " ", name).strip().lower()
    for a, b in (("ü", "u"), ("ö", "o"), ("ä", "a"), ("ß", "ss")):
        name = name.replace(a, b)
    if "," in name:
        last, first = name.split(",", 1)
        return "%s, %s" % (last.strip(), first.strip())
    parts = name.split()
    if len(parts) >= 2:
        return "%s, %s" % (parts[-1], " ".join(parts[:-1]))
    return name


def collect_reviewers():
    # Exclude the journal management team (who compile the reports and are
    # listed on every one of them). Loaded from editorial_team.csv.
    manage_names = set()
    team_path = os.path.join(REPO, "editorial_team.csv")
    if os.path.exists(team_path):
        import csv
        with open(team_path, encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                grp = (row.get("role_group") or "").strip().lower()
                if grp == "journal management":
                    nm = normalize_name(row.get("name") or "")
                    if nm:
                        manage_names.add(nm)

    reviewers = {}
    page = 1
    while True:
        url = ZENODO_API + "?" + urllib.parse.urlencode(
            {"size": 25, "sort": "newest", "page": page})
        data = _get(url)
        hits = data.get("hits") or {}
        for h in (hits.get("hits") or []):
            meta = h.get("metadata") or {}
            if (meta.get("resource_type") or {}).get("subtype") != "peerreview":
                continue
            for c in (meta.get("creators") or []):
                name = (c.get("name") or "").strip()
                orcid = (c.get("orcid") or "").strip()
                # Skip journal management compilers.
                if normalize_name(name) in manage_names:
                    continue
                if not name:
                    continue
                key = orcid or name
                if key in reviewers:
                    continue
                reviewers[key] = {
                    "name": name,
                    "orcid": orcid or "",
                    "country": author_country(orcid),
                }
                print("  reviewer: %-40s %s" % (name, orcid or ""))
        total = hits.get("total", 0)
        page += 1
        if not (hits.get("hits")) or len(reviewers) >= total or page > 10:
            break
        time.sleep(0.2)
    return reviewers


def person_list(people):
    return sorted(
        [{"name": p["name"], "orcid": p["orcid"],
          "country": p["country"], "gender": infer_gender(p["name"])}
         for p in people.values()],
        key=lambda p: p["name"].lower())


def totals(people):
    by_country = {}
    by_gender = {}
    for p in people:
        if p["country"]:
            by_country[p["country"]] = by_country.get(p["country"], 0) + 1
        if p["gender"] != "unknown":
            by_gender[p["gender"]] = by_gender.get(p["gender"], 0) + 1
    return {"count": len(people),
            "byCountry": dict(sorted(by_country.items())),
            "byGender": by_gender}


def write_json(path, payload):
    new = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    old = ""
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            old = fh.read()
    if new == old:
        print("%s unchanged (%d people)." % (os.path.basename(path),
                                             len(payload["authors"] if "authors" in payload else payload["reviewers"])))
        return
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(new)
    print("Wrote %s (%d people)." % (os.path.basename(path),
                                     len(payload["authors"] if "authors" in payload else payload["reviewers"])))


def main():
    print("Collecting authors from OpenAlex...")
    authors = collect_authors()
    print("Collecting reviewers from Zenodo review reports...")
    reviewers = collect_reviewers()

    author_list = person_list(authors)
    reviewer_list = person_list(reviewers)

    write_json(os.path.join(REPO, "authors.json"), {
        "generated": datetime.date.today().isoformat(),
        "source": "OpenAlex (by DOI); OJS fallback",
        "authors": author_list,
        "totals": totals(author_list),
    })
    write_json(os.path.join(REPO, "reviewers.json"), {
        "generated": datetime.date.today().isoformat(),
        "source": "Zenodo review reports (r2 community)",
        "reviewers": reviewer_list,
        "totals": totals(reviewer_list),
    })

    print("\nAuthors: %d | Reviewers: %d" % (len(author_list), len(reviewer_list)))


if __name__ == "__main__":
    main()
