import json
from datetime import date, timedelta
from leadfinder import store as S

ROW = {"place_id": "p1", "name": "Sharma Furniture", "phone": "+91 98370 12345", "area": "Meerut",
       "website_status": "none", "lead_score": 80, "rating": 4.5, "reviews": 20, "junk": "ignored"}

def test_sqlite_roundtrip(tmp_path):
    st = S.SQLiteStore(tmp_path / "t.db")
    assert st.add([ROW, {**ROW, "place_id": "p2", "name": "B"}]) == 2
    assert st.add([ROW]) == 0                                  # duplicate ignored
    st.update("p1", {"status": "Won", "notes": "paid 5k", "name": "hacked"})   # name not editable
    rows = {r["place_id"]: r for r in st.all()}
    assert rows["p1"]["status"] == "Won" and rows["p1"]["notes"] == "paid 5k" and rows["p1"]["name"] == "Sharma Furniture"
    assert rows["p1"]["lead_score"] == 80 and rows["p1"]["rating"] == 4.5
    assert rows["p2"]["status"] == "New"
    st.delete(["p2"]); assert st.ids() == {"p1"}

def test_status_rules():
    ch = S.apply_status_rules({"status": "Messaged"}, {"follow_up": None})
    assert ch["follow_up"] == (date.today() + timedelta(days=3)).isoformat()
    assert "follow_up" not in S.apply_status_rules({"status": "Messaged"}, {"follow_up": date.today()})
    assert S.apply_status_rules({"status": "Won"}, {})["follow_up"] is None

def test_supabase_requests():
    calls = []
    class Resp:
        def __init__(self, data, code=201): self._d, self.status_code, self.text = data, code, ""
        def json(self): return self._d
    class Sess:
        def post(self, url, params, data, headers, timeout):
            calls.append(("post", url, params, json.loads(data), headers["Prefer"])); return Resp([{"place_id": "p1"}])
        def get(self, url, params, headers, timeout):
            calls.append(("get", params)); return Resp([{"place_id": "p1", "status": "New"}], 200)
        def patch(self, url, params, data, headers, timeout):
            calls.append(("patch", params, json.loads(data))); return Resp(None, 204)
        def delete(self, url, params, headers, timeout):
            calls.append(("delete", params)); return Resp(None, 204)
    sb = S.SupabaseStore("https://abc.supabase.co", "KEY", session=Sess())
    assert sb.add([ROW]) == 1
    assert calls[0][1] == "https://abc.supabase.co/rest/v1/leads" and calls[0][2] == {"on_conflict": "place_id"}
    assert "ignore-duplicates" in calls[0][4] and "junk" not in calls[0][3][0] and calls[0][3][0]["status"] == "New"
    assert sb.ids() == {"p1"}
    sb.update("p1", {"status": "Replied"}); assert calls[-1][1] == {"place_id": "eq.p1"} and calls[-1][2]["status"] == "Replied"
    sb.delete(["p1", "p2"]); assert calls[-1][1] == {"place_id": 'in.("p1","p2")'}

def test_compute_changes():
    from datetime import date
    orig = [{"place_id": "a", "status": "New", "notes": "", "follow_up": None},
            {"place_id": "b", "status": "New", "notes": "x", "follow_up": date(2026, 12, 5)},
            {"place_id": "c", "status": "New", "notes": "", "follow_up": None}]
    edited = [{"place_id": "a", "status": "Messaged", "notes": "", "follow_up": None, "remove": False},
              {"place_id": "b", "status": "New", "notes": "x", "follow_up": date(2026, 12, 5), "remove": False},
              {"place_id": "c", "status": "New", "notes": "", "follow_up": None, "remove": True}]
    up, rm = S.compute_changes(orig, edited)
    assert rm == ["c"] and list(up) == ["a"]
    assert up["a"]["status"] == "Messaged" and up["a"]["follow_up"]   # auto follow-up date set
    up2, _ = S.compute_changes(orig, [{**orig[1], "follow_up": None, "remove": False}])
    assert up2 == {"b": {"follow_up": None}}
