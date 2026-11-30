"""
Core logic: search Google Places (New) Text Search, keep businesses with no real
website, enrich phone numbers (mobile -> WhatsApp link), score and export.

Only the official Places API is used (no scraping of Google Maps pages).
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.parse
from dataclasses import dataclass, asdict
from datetime import date
from pathlib import Path

import phonenumbers
from phonenumbers import PhoneNumberType
import requests

SEARCH_URL = "https://places.googleapis.com/v1/places:searchText"

# Only the fields we need. websiteUri / phone fields put the request in the
# "Text Search Enterprise" SKU (1,000 free req/month global, 7,000 on India billing).
FIELD_MASK = ",".join([
    "places.id",
    "places.displayName",
    "places.formattedAddress",
    "places.shortFormattedAddress",
    "places.nationalPhoneNumber",
    "places.internationalPhoneNumber",
    "places.websiteUri",
    "places.googleMapsUri",
    "places.rating",
    "places.userRatingCount",
    "places.businessStatus",
    "places.primaryTypeDisplayName",
    "nextPageToken",
])

# A "website" on one of these domains is not a real website -> still a lead.
SOCIAL_OR_DIRECTORY = [
    "facebook.com", "fb.com", "fb.me", "instagram.com", "linktr.ee", "linkedin.com",
    "twitter.com", "x.com", "tiktok.com", "youtube.com", "wa.me", "whatsapp.com",
    "yelp.", "yellowpages.", "truelocal.com.au", "hipages.com.au", "oneflare.com.au",
    "localsearch.com.au", "hotfrog.", "nextdoor.com", "thumbtack.com", "angi.com",
    "checkatrade.com", "bark.com", "google.com", "g.page", "goo.gl", "maps.app.goo.gl",
    "justdial.com", "sulekha.com", "indiamart.com", "tradeindia.com", "magicpin.in",
    "zomato.com", "swiggy.com", "practo.com", "urbancompany.com", "yell.com", "yellow.co.nz",
    "dial4trade.com", "asklaila.com", "grotal.com",
]

# Directories to check per country (one-click Google "site:" search per lead).
DIRECTORIES = {
    "IN": ["justdial.com", "sulekha.com", "indiamart.com"],
    "AU": ["yellowpages.com.au", "truelocal.com.au", "hotfrog.com.au"],
    "US": ["yellowpages.com", "yelp.com", "bbb.org"],
    "GB": ["yell.com", "yelp.co.uk", "checkatrade.com"],
    "CA": ["yellowpages.ca", "yelp.ca", "canpages.ca"],
    "NZ": ["yellow.co.nz", "finda.co.nz", "nocowboys.co.nz"],
    "AE": ["yellowpages-uae.com", "connect.ae", "yelp.com"],
}
DEFAULT_DIRECTORIES = ["yelp.com", "hotfrog.com", "facebook.com"]
# Free site builders / dead Google Business sites -> "weak website" (optional lead).
WEAK_WEBSITE = [
    "business.site",  # Google Business Profile sites were shut down in 2024: these links are dead
    "sites.google.com", "wixsite.com", "weebly.com", "godaddysites.com", "square.site",
    "wordpress.com", "blogspot.", "jimdosite.com", "webnode.", "carrd.co", "site123.me",
    "ueniweb.com", "strikingly.com", "mystrikingly.com",
]

DEFAULT_PITCH = (
    "Hi {name}, I'm {your_name}, a web developer. I came across your business on "
    "Google Maps and noticed you don't have a website yet, so I made a free demo "
    "site for you: {demo_link}\n\nIf you like it, I can put it live on your own "
    "domain. No obligation, and just reply STOP if you'd rather not hear from me."
)
FIX_PITCH = (
    "Hi {name}, I'm {your_name}, a web developer. I was looking at your business on Google "
    "Maps and noticed a problem with your website: {issue}. That can quietly cost you "
    "customers. I can fix it or build you a modern one; here's a quick sample: {demo_link}"
    "\n\nNo obligation, and just reply STOP if you'd rather not hear from me."
)
LEAD_STATUSES = ("none", "social_only", "weak_website", "dead_website", "bad_website")


class PlacesAPIError(RuntimeError):
    pass


@dataclass
class Lead:
    place_id: str
    name: str
    category: str
    address: str
    area: str
    website_status: str          # none | social_only | weak_website | dead_website | bad_website
    existing_link: str
    website_issues: str          # dead/bad websites: what's wrong ("Not mobile-friendly; No HTTPS")
    verification: str            # verified | possible_site | not_checked  (for no-website leads)
    found_site: str              # site found during verification (then it's probably not a lead)
    phone: str                   # international format
    phone_type: str              # mobile | landline | unknown | none
    whatsapp_link: str           # wa.me link (mobile numbers only; not verified)
    email: str                   # Places API has no email; filled only by manual research
    email_search_link: str
    facebook_search_link: str
    country: str
    directory_1: str             # Google "site:" search for this business on a local directory
    directory_2: str
    directory_3: str
    rating: float | None
    reviews: int
    maps_link: str
    lead_score: int
    search_query: str


# --------------------------------------------------------------------------- API

def text_search(api_key: str, query: str, max_pages: int = 3, region_code: str | None = None,
                language: str = "en", session: requests.Session | None = None,
                page_delay: float = 1.5) -> tuple[list[dict], int]:
    """Run one Text Search query, following up to max_pages (20 results each, 60 max).
    Returns (places, number_of_billable_requests)."""
    s = session or requests.Session()
    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": api_key,
        "X-Goog-FieldMask": FIELD_MASK,
    }
    body: dict = {"textQuery": query, "pageSize": 20, "languageCode": language}
    if region_code:
        body["regionCode"] = region_code.upper()

    places: list[dict] = []
    calls = 0
    for _ in range(max(1, min(max_pages, 3))):
        r = s.post(SEARCH_URL, headers=headers, json=body, timeout=30)
        calls += 1
        if r.status_code != 200:
            try:
                msg = r.json().get("error", {}).get("message", r.text)
            except ValueError:
                msg = r.text
            raise PlacesAPIError(f"Places API {r.status_code}: {msg}")
        data = r.json()
        places.extend(data.get("places", []))
        token = data.get("nextPageToken")
        if not token:
            break
        body = {**body, "pageToken": token}
        if page_delay:
            time.sleep(page_delay)
    return places, calls


# ---------------------------------------------------------------------- helpers

def classify_website(url: str | None) -> str:
    if not url:
        return "none"
    host = urllib.parse.urlparse(url if "://" in url else "http://" + url).netloc.lower()
    host = host.removeprefix("www.").removeprefix("m.")
    full = (host + urllib.parse.urlparse(url).path).lower()
    if any(d in host or d in full for d in SOCIAL_OR_DIRECTORY):
        return "social_only"
    if any(d in host for d in WEAK_WEBSITE):
        return "weak_website"
    return "has_website"


def analyse_phone(international: str | None, national: str | None,
                  region_hint: str | None = None) -> tuple[str, str, str]:
    """Return (e164_or_raw, phone_type, whatsapp_link)."""
    raw = international or national
    if not raw:
        return "", "none", ""
    try:
        num = phonenumbers.parse(raw, None if raw.strip().startswith("+") else (region_hint or "US"))
    except phonenumbers.NumberParseException:
        return raw, "unknown", ""
    pretty = phonenumbers.format_number(num, phonenumbers.PhoneNumberFormat.INTERNATIONAL)
    t = phonenumbers.number_type(num)
    if t == PhoneNumberType.MOBILE:
        kind = "mobile"
    elif t == PhoneNumberType.FIXED_LINE_OR_MOBILE:   # e.g. US/CA: can't tell, often WhatsApp-able
        kind = "mobile_or_landline"
    elif t in (PhoneNumberType.FIXED_LINE, PhoneNumberType.TOLL_FREE,
               PhoneNumberType.SHARED_COST, PhoneNumberType.VOIP):
        kind = "landline"
    else:
        kind = "unknown"
    wa = ""
    if kind in ("mobile", "mobile_or_landline"):
        e164 = phonenumbers.format_number(num, phonenumbers.PhoneNumberFormat.E164)
        wa = "https://wa.me/" + e164.lstrip("+")
    return pretty, kind, wa


def area_from_address(place: dict) -> str:
    """Suburb/city: last part of the short address ("12 Smith St, Belconnen" -> "Belconnen")."""
    short = place.get("shortFormattedAddress") or ""
    if "," in short:
        return short.rsplit(",", 1)[1].strip()
    full = place.get("formattedAddress") or ""
    parts = [p.strip() for p in full.split(",") if p.strip()]
    # drop country, then strip postcode/state digits from the locality part
    if len(parts) >= 2:
        return re.sub(r"\s+\d{3,}.*$", "", parts[-2]).strip()
    return short or full


def score(website_status: str, phone_type: str, rating: float | None, reviews: int,
          verification: str = "not_checked") -> int:
    s = 0
    s += {"mobile": 35, "mobile_or_landline": 25, "landline": 15, "unknown": 10}.get(phone_type, 0)
    s += round(min(reviews, 50) / 50 * 30)          # active, real customers
    s += 10 if (rating or 0) >= 4.0 else 0          # cares about reputation
    s += {"social_only": 15, "weak_website": 10, "none": 12, "dead_website": 22,
          "bad_website": 14}.get(website_status, 0)
    s += {"verified": 5, "possible_site": -30}.get(verification, 0)
    if reviews == 0:
        s -= 10                                     # may be a dead/ghost listing
    return max(0, min(100, s))


def detect_country(place: dict, region_hint: str | None) -> str:
    raw = place.get("internationalPhoneNumber")
    if raw:
        try:
            rc = phonenumbers.region_code_for_number(phonenumbers.parse(raw, None))
            if rc:
                return rc
        except phonenumbers.NumberParseException:
            pass
    addr = (place.get("formattedAddress") or "").lower()
    for name, code in (("india", "IN"), ("australia", "AU"), ("united kingdom", "GB"), ("usa", "US"),
                       ("united states", "US"), ("canada", "CA"), ("new zealand", "NZ"),
                       ("united arab emirates", "AE")):
        if addr.endswith(name):
            return code
    return (region_hint or "").upper()


def directory_links(name: str, area: str, country: str) -> list[str]:
    links = []
    for d in DIRECTORIES.get(country, DEFAULT_DIRECTORIES):
        q = urllib.parse.quote_plus(f'site:{d} "{name}" {area}')
        links.append(f"https://www.google.com/search?q={q}")
    return (links + ["", "", ""])[:3]


def build_lead(place: dict, query: str, region_hint: str | None, status: str | None = None,
               issues: str = "") -> Lead | None:
    if place.get("businessStatus") not in (None, "OPERATIONAL"):
        return None
    site = place.get("websiteUri")
    status = status or classify_website(site)
    if status not in LEAD_STATUSES:
        return None
    name = (place.get("displayName") or {}).get("text", "")
    area = area_from_address(place)
    phone, ptype, wa = analyse_phone(place.get("internationalPhoneNumber"),
                                     place.get("nationalPhoneNumber"), region_hint)
    reviews = int(place.get("userRatingCount") or 0)
    rating = place.get("rating")
    q_email = urllib.parse.quote_plus(f'"{name}" {area} email')
    q_fb = urllib.parse.quote_plus(f"{name} {area}")
    country = detect_country(place, region_hint)
    d1, d2, d3 = directory_links(name, area, country)
    return Lead(
        place_id=place.get("id", ""),
        name=name,
        category=(place.get("primaryTypeDisplayName") or {}).get("text", ""),
        address=place.get("formattedAddress", ""),
        area=area,
        website_status=status,
        existing_link=site or "",
        website_issues=issues,
        verification="not_checked",
        found_site="",
        phone=phone,
        phone_type=ptype,
        whatsapp_link=wa,
        email="",
        email_search_link=f"https://www.google.com/search?q={q_email}",
        facebook_search_link=f"https://www.facebook.com/search/pages/?q={q_fb}",
        country=country,
        directory_1=d1, directory_2=d2, directory_3=d3,
        rating=rating,
        reviews=reviews,
        maps_link=place.get("googleMapsUri", ""),
        lead_score=score(status, ptype, rating, reviews),
        search_query=query,
    )


def pitch_link(lead: dict, template: str, your_name: str, demo_link: str,
               fix_template: str = FIX_PITCH) -> str:
    """WhatsApp link with the right message: 'no website' pitch or 'your website has a problem' pitch."""
    if not lead.get("whatsapp_link"):
        return ""
    issue = (lead.get("website_issues") or "").split(";")[0].strip()
    tpl = fix_template if lead.get("website_status") in ("dead_website", "bad_website") else template
    issue = issue[:1].lower() + issue[1:] if issue else "it isn't working properly"
    text = tpl.format(name=lead["name"], area=lead.get("area", ""), issue=issue,
                      your_name=your_name, demo_link=demo_link or "[demo link]")
    return lead["whatsapp_link"] + "?text=" + urllib.parse.quote(text)


# ------------------------------------------------------------------- main entry

def find_leads(api_key: str, category: str, locations: list[str], max_pages: int = 3,
               include_weak: bool = True, region_code: str | None = None,
               skip_ids: set[str] | None = None, session: requests.Session | None = None,
               progress=None, page_delay: float = 1.5, verify_no_website: bool = False,
               audit_websites: bool = False, serper_key: str | None = None,
               http_session: requests.Session | None = None, resolver=None) -> tuple[list[Lead], dict]:
    """Search `category in <location>` for every location, dedupe, keep leads.

    verify_no_website: double-check no-website leads (guessed domains + optional web search).
    audit_websites:    check businesses that DO list a website; dead/bad ones become leads.
    progress:          optional callback(message: str).
    """
    from . import verify as V
    say = progress or (lambda msg: None)
    seen: set[str] = set()
    leads: list[Lead] = []
    to_audit: list[tuple[dict, str]] = []
    stats = {"requests": 0, "scanned": 0, "has_website": 0, "closed": 0, "already_exported": 0,
             "dead_websites": 0, "bad_websites": 0, "verified": 0, "possible_site": 0, "leads": 0}
    skip_ids = skip_ids or set()
    locs = [l.strip() for l in locations if l.strip()] or [""]
    for i, loc in enumerate(locs):
        query = f"{category} in {loc}" if loc else category
        say(f"Searching {i + 1}/{len(locs)}: {query}")
        places, calls = text_search(api_key, query, max_pages, region_code,
                                    session=session, page_delay=page_delay)
        stats["requests"] += calls
        for p in places:
            pid = p.get("id")
            if not pid or pid in seen:
                continue
            seen.add(pid)
            stats["scanned"] += 1
            if p.get("businessStatus") not in (None, "OPERATIONAL"):
                stats["closed"] += 1
                continue
            if pid in skip_ids:
                stats["already_exported"] += 1
                continue
            status = classify_website(p.get("websiteUri"))
            if status == "has_website":
                if audit_websites:
                    to_audit.append((p, query))
                else:
                    stats["has_website"] += 1
                continue
            if status == "weak_website" and not include_weak:
                stats["has_website"] += 1
                continue
            lead = build_lead(p, query, region_code, status)
            if lead:
                leads.append(lead)

    http = http_session or requests.Session()
    if to_audit:
        say(f"Checking {len(to_audit)} websites for problems…")
        audits = V.run_parallel(lambda pq: V.audit_website(pq[0]["websiteUri"], http, classify_website),
                                to_audit)
        for (p, query), a in zip(to_audit, audits):
            if a.status == "ok":
                stats["has_website"] += 1
                continue
            stats["dead_websites" if a.status == "dead_website" else "bad_websites"] += 1
            lead = build_lead(p, query, region_code, a.status, "; ".join(a.issues))
            if lead:
                leads.append(lead)

    if verify_no_website:
        targets = [l for l in leads if l.website_status in ("none", "social_only")]
        if targets:
            say(f"Double-checking {len(targets)} businesses really have no website…")
            kw = {"serper_key": serper_key, "classify": classify_website}
            if resolver:
                kw["resolver"] = resolver
            results = V.run_parallel(
                lambda l: V.verify_no_website(l.name, l.phone, l.area, l.country or region_code, http, **kw),
                targets)
            for l, v in zip(targets, results):
                l.verification, l.found_site = v.status, v.found_site
                stats["verified" if v.status == "verified" else "possible_site"] += 1

    for l in leads:
        l.lead_score = score(l.website_status, l.phone_type, l.rating, l.reviews, l.verification)
    leads.sort(key=lambda l: l.lead_score, reverse=True)
    stats["leads"] = len(leads)
    return leads, stats


def leads_to_rows(leads: list[Lead]) -> list[dict]:
    return [asdict(l) for l in leads]


# -------------------------------------------------------- local state (no cloud)

DATA_DIR = Path(os.environ.get("LEADFINDER_DATA", Path(__file__).resolve().parent.parent / "data"))


def _load(path: Path, default):
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, ValueError):
        return default


def _save(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2))


def load_exported_ids() -> set[str]:
    return set(_load(DATA_DIR / "exported_place_ids.json", []))


def mark_exported(ids: list[str]) -> None:
    allids = load_exported_ids() | set(ids)
    _save(DATA_DIR / "exported_place_ids.json", sorted(allids))


def add_usage(n: int) -> int:
    """Track billable requests per calendar month locally. Returns this month's total."""
    path = DATA_DIR / "usage.json"
    usage = _load(path, {})
    key = date.today().strftime("%Y-%m")
    usage[key] = usage.get(key, 0) + n
    _save(path, usage)
    return usage[key]


def month_usage() -> int:
    return _load(DATA_DIR / "usage.json", {}).get(date.today().strftime("%Y-%m"), 0)
