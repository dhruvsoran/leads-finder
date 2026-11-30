from datetime import date
import requests
from leadfinder import verify as V, core

class R:
    def __init__(self, url, status=200, html=""):
        self.url, self.status_code, self._b, self.encoding = url, status, html.encode(), "utf-8"
    def iter_content(self, n): yield self._b

class FakeHTTP:
    """routes: url-prefix -> R | Exception"""
    def __init__(self, routes): self.routes = routes; self.calls = []
    def get(self, url, **k):
        self.calls.append(url)
        for pre, res in self.routes.items():
            if url.startswith(pre):
                if isinstance(res, Exception): raise res
                return res
        raise requests.exceptions.ConnectionError("Failed to resolve: Name or service not known")

MOBILE = '<meta name="viewport" content="width=device-width">'

def test_domain_candidates_and_tokens():
    assert V.key_tokens("Sharma Furniture Works") == ["sharma", "furniture"]
    c = V.domain_candidates("Sharma Furniture Works Pvt Ltd", "IN")
    assert "sharmafurnitureworks.com" in c and "sharmafurniture.in" in c and "sharma-furniture-works.co.in" in c

def test_verify_finds_hidden_site_by_phone():
    http = FakeHTTP({"https://sharmafurniture.in": R("https://sharmafurniture.in/", html="<title>Home</title> Call 98370 12345")})
    v = V.verify_no_website("Sharma Furniture Works", "+91 98370 12345", "Meerut", "IN", http,
                            resolver=lambda h: h == "sharmafurniture.in")
    assert v.status == "possible_site" and "phone" in v.reason

def test_verify_ignores_unrelated_and_parked_domains():
    http = FakeHTTP({"https://royalwoodcraft.com": R("https://royalwoodcraft.com", html="<title>Royal Casino</title> slots"),
                     "https://royalwoodcraft.in": R("https://royalwoodcraft.in", html="This domain is for sale! Buy this domain")})
    v = V.verify_no_website("Royal Wood Craft", "+91 99270 55443", "Meerut", "IN", http, resolver=lambda h: True)
    assert v.status == "verified"

def test_verify_serper_skips_directories():
    class S(FakeHTTP):
        def post(self, url, **k):
            class J:
                status_code = 200
                def json(self): return {"organic": [
                    {"link": "https://www.justdial.com/Meerut/Verma-Carpentry", "title": "Verma Carpentry Services - Justdial"},
                    {"link": "https://vermacarpentry.co/", "title": "Verma Carpentry | Meerut"}]}
            return J()
    v = V.verify_no_website("Verma Carpentry Services", "", "Meerut", "IN", S({}), resolver=lambda h: False,
                            serper_key="k", classify=core.classify_website)
    assert v.status == "possible_site" and v.found_site == "https://vermacarpentry.co/"

def test_audit_dead_parked_bad_ok():
    cls = core.classify_website
    http = FakeHTTP({
        "https://expired.in": requests.exceptions.ConnectionError("getaddrinfo failed"),
        "https://parked.com": R("https://sedo.com/search?domain=parked.com", html="x"),
        "https://err.com": R("https://err.com", 500),
        "https://old.com": R("http://old.com/", html="<p>" + "text " * 100 + "</p> © 2016 Old Co"),
        "https://good.com": R("https://good.com/", html=MOBILE + "<p>" + "hello " * 100 + "</p> © 2026"),
        "https://fb.com": R("https://www.facebook.com/bizpage", html=MOBILE),
        "https://cf.com": R("https://cf.com", 403),
    })
    today = date(2026, 11, 30)
    assert V.audit_website("https://expired.in", http, cls, today).issues[0].startswith("Domain doesn't exist")
    assert V.audit_website("https://parked.com", http, cls, today).status == "dead_website"
    assert V.audit_website("https://err.com", http, cls, today).status == "dead_website"
    old = V.audit_website("https://old.com", http, cls, today)
    assert old.status == "bad_website" and any("No HTTPS" in i for i in old.issues) \
        and any("Not mobile" in i for i in old.issues) and any("2016" in i for i in old.issues)
    assert V.audit_website("https://good.com", http, cls, today).status == "ok"
    assert V.audit_website("https://fb.com", http, cls, today).status == "bad_website"
    assert V.audit_website("https://cf.com", http, cls, today).status == "ok"

def test_find_leads_with_audit_and_verify():
    from test_core import FakeSession
    http = FakeHTTP({"https://hassite.com.au": requests.exceptions.ConnectionError("Name or service not known")})
    leads, stats = core.find_leads("K", "carpenter", ["X"], 3, True, "AU", session=FakeSession(), page_delay=0,
                                   verify_no_website=True, audit_websites=True, http_session=http,
                                   resolver=lambda h: False)
    byname = {l.name: l for l in leads}
    assert byname["Has Site Pty"].website_status == "dead_website" and stats["dead_websites"] == 1
    assert byname["A & G Carpentry"].verification == "verified" and stats["verified"] == 2
    assert byname["Old Google Site"].verification == "not_checked"
    link = core.pitch_link(core.leads_to_rows([byname["A & G Carpentry"]])[0], core.DEFAULT_PITCH, "D", "")
    assert "don%27t%20have%20a%20website" in link

def test_fix_pitch():
    lead = {"name": "X", "whatsapp_link": "https://wa.me/1", "website_status": "bad_website",
            "website_issues": "Not mobile-friendly; No HTTPS"}
    assert "not%20mobile-friendly" in core.pitch_link(lead, core.DEFAULT_PITCH, "D", "")
