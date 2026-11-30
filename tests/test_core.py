import json
from leadfinder import core

PAGE1 = {"places": [
    {"id": "a", "displayName": {"text": "A & G Carpentry"}, "formattedAddress": "5 Smith St, Isabella Plains ACT 2905, Australia",
     "shortFormattedAddress": "5 Smith St, Isabella Plains", "internationalPhoneNumber": "+61 412 345 678",
     "rating": 4.8, "userRatingCount": 37, "businessStatus": "OPERATIONAL", "googleMapsUri": "https://maps.google.com/?cid=1",
     "primaryTypeDisplayName": {"text": "Carpenter"}},
    {"id": "b", "displayName": {"text": "Has Site Pty"}, "websiteUri": "https://hassite.com.au/", "businessStatus": "OPERATIONAL"},
    {"id": "c", "displayName": {"text": "FB Only Builders"}, "websiteUri": "https://www.facebook.com/fbonly",
     "internationalPhoneNumber": "+61 2 6123 4567", "userRatingCount": 5, "rating": 3.9, "businessStatus": "OPERATIONAL",
     "formattedAddress": "1 X Rd, Duffy ACT 2611, Australia"},
  ], "nextPageToken": "tok"}
PAGE2 = {"places": [
    {"id": "d", "displayName": {"text": "Closed Co"}, "businessStatus": "CLOSED_PERMANENTLY"},
    {"id": "e", "displayName": {"text": "Old Google Site"}, "websiteUri": "https://oldsite.business.site/", "businessStatus": "OPERATIONAL"},
    {"id": "a", "displayName": {"text": "A & G Carpentry"}, "businessStatus": "OPERATIONAL"},
  ]}

class Resp:
    def __init__(self, data, code=200): self._d, self.status_code, self.text = data, code, json.dumps(data)
    def json(self): return self._d

class FakeSession:
    def __init__(self): self.calls = []
    def post(self, url, headers, json, timeout):
        self.calls.append((headers, json))
        return Resp(PAGE2 if "pageToken" in json else PAGE1)

def test_find_leads():
    s = FakeSession()
    leads, stats = core.find_leads("KEY", "carpenter", ["Canberra ACT"], 3, True, "AU", session=s, page_delay=0)
    assert stats["requests"] == 2
    assert s.calls[0][0]["X-Goog-FieldMask"].startswith("places.id")
    assert s.calls[1][1]["pageToken"] == "tok"
    names = {l.name: l for l in leads}
    assert set(names) == {"A & G Carpentry", "FB Only Builders", "Old Google Site"}
    a = names["A & G Carpentry"]
    assert a.phone_type == "mobile" and a.whatsapp_link == "https://wa.me/61412345678"
    assert a.area == "Isabella Plains" and a.website_status == "none"
    assert names["FB Only Builders"].website_status == "social_only"
    assert names["FB Only Builders"].phone_type == "landline" and names["FB Only Builders"].whatsapp_link == ""
    assert names["FB Only Builders"].area == "Duffy ACT"
    assert names["Old Google Site"].website_status == "weak_website"
    assert leads[0].name == "A & G Carpentry"  # highest score first
    assert stats["closed"] == 1 and stats["has_website"] == 1

def test_skip_weak_and_exported():
    leads, stats = core.find_leads("KEY", "carpenter", ["X"], 3, False, "AU", skip_ids={"a"}, session=FakeSession(), page_delay=0)
    assert [l.name for l in leads] == ["FB Only Builders"]
    assert stats["already_exported"] == 1

def test_pitch_and_phones():
    lead = {"name": "Bob's", "area": "Duffy", "whatsapp_link": "https://wa.me/61412345678"}
    link = core.pitch_link(lead, core.DEFAULT_PITCH, "Dhruv", "https://demo.example")
    assert link.startswith("https://wa.me/61412345678?text=Hi%20Bob") and "demo.example" in link
    assert core.analyse_phone(None, "0412 345 678", "AU")[1] == "mobile"
    assert core.analyse_phone("+1 512-555-0134", None)[1] in ("mobile_or_landline", "unknown")
    assert core.analyse_phone("+44 7911 123456", None)[1] == "mobile"
    assert core.classify_website("https://linktr.ee/x") == "social_only"
    assert core.classify_website("http://bob.wixsite.com/site") == "weak_website"

def test_api_error():
    class Bad:
        def post(self, *a, **k): return Resp({"error": {"message": "API key not valid"}}, 400)
    try:
        core.find_leads("K", "c", ["x"], session=Bad(), page_delay=0); assert False
    except core.PlacesAPIError as e:
        assert "API key not valid" in str(e)

def test_india_lead():
    p = {"id": "in1", "displayName": {"text": "Sharma Furniture Works"}, "businessStatus": "OPERATIONAL",
         "websiteUri": "https://www.justdial.com/Meerut/Sharma-Furniture-Works/0121PX121-X121-abc",
         "internationalPhoneNumber": "+91 98765 43210", "userRatingCount": 22, "rating": 4.3,
         "formattedAddress": "Shop 4, Abu Lane, Meerut, Uttar Pradesh 250001, India",
         "shortFormattedAddress": "Shop 4, Abu Lane, Meerut"}
    lead = core.build_lead(p, "carpenter in Meerut", "IN")
    assert lead.website_status == "social_only" and lead.country == "IN"
    assert lead.phone_type == "mobile" and lead.whatsapp_link == "https://wa.me/919876543210"
    assert lead.area == "Meerut"
    assert "site%3Ajustdial.com" in lead.directory_1 and "sulekha" in lead.directory_2 and "indiamart" in lead.directory_3
    landline = core.analyse_phone("+91 121 266 0000", None)
    assert landline[1] == "landline" and landline[2] == ""

def test_au_directories():
    leads, _ = core.find_leads("KEY", "carpenter", ["X"], 3, True, "AU", session=FakeSession(), page_delay=0)
    assert all("yellowpages.com.au" in l.directory_1 for l in leads)
