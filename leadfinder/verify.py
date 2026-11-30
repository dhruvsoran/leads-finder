"""
#1  Verify "no website": guess the business's likely domains, check DNS and the page itself
    (does it mention the business name / phone?), plus an optional web search (Serper.dev).
#2  Audit listed websites: dead / expired / parked, broken SSL, no HTTPS, not mobile-friendly,
    outdated, slow. Dead or bad sites become leads.

Everything here is plain HTTP + DNS, so it needs no paid API (Serper is optional).
"""
from __future__ import annotations

import re
import socket
import time
import unicodedata
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date

import requests

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
      "Accept-Language": "en;q=0.9"}
MAX_BYTES = 400_000

TLDS = {
    "IN": [".com", ".in", ".co.in"], "AU": [".com.au", ".com"], "US": [".com", ".net"],
    "GB": [".co.uk", ".com"], "CA": [".ca", ".com"], "NZ": [".co.nz", ".com"],
    "AE": [".ae", ".com"], "SG": [".sg", ".com"], "ZA": [".co.za", ".com"],
    "IE": [".ie", ".com"], "DE": [".de", ".com"],
}
LEGAL = {"pvt", "ltd", "private", "limited", "llc", "inc", "plc", "co", "company", "pty", "llp", "corp"}
GENERIC = LEGAL | {"the", "and", "of", "a", "an", "shop", "store", "services", "service", "works", "work",
                   "center", "centre", "enterprises", "enterprise", "traders", "trading", "group", "new",
                   "best", "studio", "solutions", "india", "agency", "house", "point", "zone", "world",
                   "my", "your", "home", "hub", "mart", "&"}
PARKING_HOSTS = ("sedo.com", "dan.com", "afternic.com", "hugedomains.com", "parkingcrew", "bodis.com",
                 "above.com", "godaddy.com", "namecheap.com", "parklogic", "domainmarket.com",
                 "undeveloped.com", "squadhelp.com", "atom.com")
PARKED_PHRASES = ("domain is for sale", "this domain may be for sale", "buy this domain",
                  "domain has expired", "domain name has expired", "this domain is parked",
                  "parked free", "parked domain", "renew this domain", "is available for purchase",
                  "hosting account has been suspended", "account suspended", "website is under construction",
                  "future home of something quite cool", "coming soon")


# ----------------------------------------------------------------------- text helpers

def _ascii(s: str) -> str:
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()


def words(name: str) -> list[str]:
    return [w for w in re.split(r"[^a-z0-9]+", _ascii(name.replace("&", " and "))) if w]


def key_tokens(name: str) -> list[str]:
    """Distinctive words of a business name: 'Sharma Furniture Works' -> ['sharma', 'furniture']."""
    return [w for w in words(name) if w not in GENERIC and len(w) >= 3]


def domain_candidates(name: str, country: str | None, limit_slugs: int = 3) -> list[str]:
    base = [w for w in words(name) if w not in LEGAL and w != "and"]
    key = key_tokens(name)
    slugs: list[str] = []
    for s in ("".join(base), "".join(key), "-".join(base), "".join(key[:2])):
        if 4 <= len(s) <= 40 and s not in slugs:
            slugs.append(s)
    tlds = TLDS.get((country or "").upper(), [".com"])
    return [s + t for s in slugs[:limit_slugs] for t in tlds]


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s or "")


def _title(html: str) -> str:
    m = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
    return re.sub(r"\s+", " ", m.group(1)).strip() if m else ""


def _visible_text(html: str) -> str:
    html = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", html)
    return re.sub(r"\s+", " ", re.sub(r"(?s)<[^>]+>", " ", html)).strip()


def page_matches_business(html: str, name: str, phone: str = "") -> tuple[bool, str]:
    """Does this page belong to the business? Phone match = certain; name match = likely."""
    phone_d = _digits(phone)
    if len(phone_d) >= 8 and phone_d[-8:] in _digits(html):
        return True, "phone number on page"
    toks = key_tokens(name)
    if not toks:
        return False, ""
    hay = _ascii(_title(html) + " " + _visible_text(html)[:20000])
    need = min(len(toks), 2)
    hits = sum(1 for t in toks if re.search(rf"\b{re.escape(t)}\b", hay))
    if hits >= need:
        return True, "business name on page"
    return False, ""


def is_parked(final_url: str, html: str) -> bool:
    host = urllib.parse.urlparse(final_url).netloc.lower()
    if any(p in host for p in PARKING_HOSTS):
        return True
    low = _ascii(html[:60000])
    text_len = len(_visible_text(html))
    return any(p in low for p in PARKED_PHRASES) and text_len < 3000


# ----------------------------------------------------------------------- HTTP helpers

@dataclass
class Fetch:
    ok: bool
    status: int = 0
    url: str = ""
    html: str = ""
    seconds: float = 0.0
    error: str = ""          # dns | ssl | timeout | connection | ""


def fetch(url: str, session: requests.Session, timeout: float = 10.0) -> Fetch:
    if "://" not in url:
        url = "https://" + url
    t0 = time.monotonic()
    try:
        r = session.get(url, headers=UA, timeout=timeout, allow_redirects=True, stream=True)
        body = b""
        for chunk in r.iter_content(32768):
            body += chunk
            if len(body) >= MAX_BYTES:
                break
        html = body.decode(r.encoding or "utf-8", errors="ignore")
        return Fetch(True, r.status_code, r.url, html, time.monotonic() - t0)
    except requests.exceptions.SSLError:
        return Fetch(False, url=url, seconds=time.monotonic() - t0, error="ssl")
    except requests.exceptions.Timeout:
        return Fetch(False, url=url, seconds=time.monotonic() - t0, error="timeout")
    except requests.exceptions.ConnectionError as e:
        msg = str(e).lower()
        kind = "dns" if any(k in msg for k in ("name or service", "nodename", "getaddrinfo",
                                                "name resolution", "no address", "failed to resolve")) \
            else "connection"
        return Fetch(False, url=url, seconds=time.monotonic() - t0, error=kind)
    except requests.RequestException as e:
        return Fetch(False, url=url, seconds=time.monotonic() - t0, error=f"other: {e}")


def default_resolver(host: str) -> bool:
    try:
        socket.getaddrinfo(host, 443)
        return True
    except (socket.gaierror, UnicodeError, OSError):
        return False


# ----------------------------------------------------------------------- #1 verification

@dataclass
class Verification:
    status: str          # verified | possible_site
    found_site: str = ""
    reason: str = ""


def serper_search(query: str, country: str | None, api_key: str, session: requests.Session) -> list[dict]:
    body = {"q": query, "num": 10}
    if country:
        body["gl"] = country.lower()
    r = session.post("https://google.serper.dev/search", json=body, timeout=15,
                     headers={"X-API-KEY": api_key, "Content-Type": "application/json"})
    if r.status_code != 200:
        return []
    return r.json().get("organic", [])


def verify_no_website(name: str, phone: str, area: str, country: str | None,
                      session: requests.Session, resolver=default_resolver,
                      serper_key: str | None = None, classify=None) -> Verification:
    # 1) guessed domains
    for host in domain_candidates(name, country):
        if not resolver(host):
            continue
        f = fetch("https://" + host, session, timeout=8)
        if not f.ok and f.error == "ssl":
            f = fetch("http://" + host, session, timeout=8)
        if not f.ok or f.status >= 400 or is_parked(f.url, f.html):
            continue
        match, why = page_matches_business(f.html, name, phone)
        if match:
            return Verification("possible_site", f.url, f"{host}: {why}")
    # 2) optional web search
    if serper_key:
        try:
            results = serper_search(f'"{name}" {area}', country, serper_key, session)
        except requests.RequestException:
            results = []
        toks = key_tokens(name)
        for res in results[:8]:
            link = res.get("link", "")
            if classify and classify(link) != "has_website":
                continue           # facebook / justdial etc. don't count as a website
            host = urllib.parse.urlparse(link).netloc.lower().removeprefix("www.")
            text = _ascii(res.get("title", "") + " " + host)
            if toks and sum(1 for t in toks if t in text) >= min(len(toks), 2):
                return Verification("possible_site", link, "found in web search")
    return Verification("verified")


# ----------------------------------------------------------------------- #2 website audit

@dataclass
class Audit:
    status: str                      # dead_website | bad_website | ok
    issues: list[str] = field(default_factory=list)
    final_url: str = ""


def audit_website(url: str, session: requests.Session, classify=None, today: date | None = None,
                  resolver=default_resolver) -> Audit:
    today = today or date.today()
    f = fetch(url, session)
    if not f.ok and f.error == "connection":
        host = urllib.parse.urlparse(url if "://" in url else "https://" + url).hostname or ""
        if host and not resolver(host):
            f.error = "dns"
    if not f.ok and f.error == "ssl":
        f2 = fetch(re.sub(r"^https://", "http://", url if "://" in url else "https://" + url), session)
        if not f2.ok:
            return Audit("dead_website", ["Website not loading (broken security certificate)"], url)
        issues = ["Broken security certificate (browsers show a warning)"]
        f = f2
    else:
        issues = []
    if not f.ok:
        reason = {"dns": "Domain doesn't exist any more (probably expired)",
                  "timeout": "Website doesn't load (times out)",
                  "connection": "Website server is down"}.get(f.error, "Website not reachable")
        return Audit("dead_website", [reason], url)
    if f.status in (404, 410) or f.status >= 500:
        return Audit("dead_website", [f"Website shows an error page (HTTP {f.status})"], f.url)
    if f.status in (401, 403, 429):
        return Audit("ok", [], f.url)          # bot protection: can't judge, assume fine
    if is_parked(f.url, f.html):
        return Audit("dead_website", ["Domain is parked / for sale or the hosting is suspended"], f.url)
    if classify and classify(f.url) != "has_website":
        return Audit("bad_website", ["Website just redirects to a social/directory page"], f.url)

    html = f.html
    if f.url.startswith("http://"):
        issues.append("No HTTPS (browsers mark it 'Not secure')")
    if not re.search(r"<meta[^>]+name=[\"']viewport[\"']", html, re.I):
        issues.append("Not mobile-friendly")
    years = [int(y) for y in re.findall(r"(?:©|&copy;|copyright)\s*(?:\d{4}\s*[-–]\s*)?((?:19|20)\d{2})",
                                        html, re.I)]
    if years and max(years) <= today.year - 3:
        issues.append(f"Looks outdated (last updated around {max(years)})")
    if f.seconds > 5:
        issues.append(f"Very slow ({f.seconds:.0f}s to load)")
    if len(_visible_text(html)) < 150 and "<script" not in html.lower():
        issues.append("Almost empty page")

    strong = any(i.startswith(("Not mobile", "Broken security", "Almost empty")) for i in issues)
    status = "bad_website" if (strong or len(issues) >= 2) else "ok"
    return Audit(status, issues, f.url)


def run_parallel(fn, items, workers: int = 16):
    if not items:
        return []
    with ThreadPoolExecutor(max_workers=min(workers, len(items))) as ex:
        return list(ex.map(fn, items))
