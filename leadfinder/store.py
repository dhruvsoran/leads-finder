"""
Lead tracker storage.

- If SUPABASE_URL + SUPABASE_KEY are set -> Supabase (free Postgres, survives restarts/redeploys).
  Create the table once with supabase_schema.sql.
- Otherwise -> local SQLite file in data/tracker.db (fine on your laptop; resets on Streamlit Cloud).
"""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests

STATUSES = ["New", "Messaged", "Replied", "Interested", "Won", "Lost"]
FOLLOW_UP_DAYS = 3
FIELDS = ["place_id", "name", "phone", "whatsapp_link", "area", "address", "category",
          "website_status", "website_issues", "existing_link", "found_site", "maps_link",
          "rating", "reviews", "lead_score", "search_query", "status", "notes", "follow_up",
          "created_at", "updated_at"]
EDITABLE = {"status", "notes", "follow_up"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def lead_to_record(row: dict) -> dict:
    rec = {k: row.get(k) for k in FIELDS if k in row}
    rec.update(status="New", notes="", follow_up=None, created_at=_now(), updated_at=_now())
    return rec


def apply_status_rules(changes: dict, current: dict) -> dict:
    """Moving to 'Messaged' without a follow-up date schedules one in 3 days."""
    if changes.get("status") == "Messaged" and not (changes.get("follow_up") or current.get("follow_up")):
        changes["follow_up"] = (date.today() + timedelta(days=FOLLOW_UP_DAYS)).isoformat()
    if changes.get("status") in ("Won", "Lost") and "follow_up" not in changes:
        changes["follow_up"] = None
    return changes


def _norm_date(v):
    if v is None or v == "" or (isinstance(v, float) and v != v):
        return None
    try:
        import pandas as pd
        if pd.isna(v):
            return None
    except (TypeError, ValueError, ImportError):
        pass
    return v.isoformat()[:10] if hasattr(v, "isoformat") else str(v)[:10]


def compute_changes(original: list[dict], edited: list[dict]) -> tuple[dict[str, dict], list[str]]:
    """Compare tracker rows before/after editing. Returns ({place_id: changes}, [place_ids to remove])."""
    orig = {r["place_id"]: r for r in original}
    updates, removes = {}, []
    for row in edited:
        pid = row["place_id"]
        if row.get("remove"):
            removes.append(pid)
            continue
        o = orig.get(pid, {})
        changes = {k: row.get(k) or "" for k in ("status", "notes") if (row.get(k) or "") != (o.get(k) or "")}
        new_fu, old_fu = _norm_date(row.get("follow_up")), _norm_date(o.get("follow_up"))
        if new_fu != old_fu:
            changes["follow_up"] = new_fu
        if changes:
            updates[pid] = apply_status_rules(changes, {"follow_up": old_fu})
    return updates, removes


class SQLiteStore:
    kind = "local"

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with self._db() as db:
            cols = ", ".join(f"{f} TEXT" if f != "place_id" else "place_id TEXT PRIMARY KEY" for f in FIELDS)
            db.execute(f"CREATE TABLE IF NOT EXISTS leads ({cols})")

    def _db(self):
        con = sqlite3.connect(self.path)
        con.row_factory = sqlite3.Row
        return con

    def add(self, rows: list[dict]) -> int:
        recs = [lead_to_record(r) for r in rows]
        with self._db() as db:
            before = db.total_changes
            for r in recs:
                keys = list(r)
                db.execute(f"INSERT OR IGNORE INTO leads ({','.join(keys)}) VALUES ({','.join('?' * len(keys))})",
                           [None if r[k] is None else str(r[k]) for k in keys])
            return db.total_changes - before

    def all(self) -> list[dict]:
        with self._db() as db:
            rows = [dict(r) for r in db.execute("SELECT * FROM leads ORDER BY updated_at DESC")]
        for r in rows:
            for k in ("rating", "lead_score", "reviews"):
                if r.get(k) not in (None, ""):
                    r[k] = float(r[k]) if k == "rating" else int(float(r[k]))
        return rows

    def ids(self) -> set[str]:
        with self._db() as db:
            return {r[0] for r in db.execute("SELECT place_id FROM leads")}

    def update(self, place_id: str, changes: dict) -> None:
        changes = {k: v for k, v in changes.items() if k in EDITABLE}
        if not changes:
            return
        changes["updated_at"] = _now()
        sets = ", ".join(f"{k} = ?" for k in changes)
        with self._db() as db:
            db.execute(f"UPDATE leads SET {sets} WHERE place_id = ?", [*changes.values(), place_id])

    def delete(self, place_ids: list[str]) -> None:
        with self._db() as db:
            db.executemany("DELETE FROM leads WHERE place_id = ?", [(p,) for p in place_ids])


class SupabaseStore:
    kind = "supabase"

    def __init__(self, url: str, key: str, table: str = "leads", session: requests.Session | None = None):
        self.base = url.rstrip("/") + f"/rest/v1/{table}"
        self.h = {"apikey": key, "Content-Type": "application/json"}
        if key.startswith("eyJ"):            # legacy service_role JWT; new sb_secret_ keys go in apikey only
            self.h["Authorization"] = f"Bearer {key}"
        self.s = session or requests.Session()

    def _check(self, r):
        if r.status_code >= 300:
            raise RuntimeError(f"Supabase error {r.status_code}: {r.text[:300]}")
        return r

    def add(self, rows: list[dict]) -> int:
        if not rows:
            return 0
        recs = [lead_to_record(r) for r in rows]
        r = self._check(self.s.post(self.base, params={"on_conflict": "place_id"}, data=json.dumps(recs),
                                    headers={**self.h, "Prefer": "resolution=ignore-duplicates,return=representation"},
                                    timeout=20))
        return len(r.json())

    def all(self) -> list[dict]:
        r = self._check(self.s.get(self.base, params={"select": "*", "order": "updated_at.desc"},
                                   headers=self.h, timeout=20))
        return r.json()

    def ids(self) -> set[str]:
        r = self._check(self.s.get(self.base, params={"select": "place_id"}, headers=self.h, timeout=20))
        return {x["place_id"] for x in r.json()}

    def update(self, place_id: str, changes: dict) -> None:
        changes = {k: v for k, v in changes.items() if k in EDITABLE}
        if not changes:
            return
        changes["updated_at"] = _now()
        self._check(self.s.patch(self.base, params={"place_id": f"eq.{place_id}"}, data=json.dumps(changes),
                                 headers={**self.h, "Prefer": "return=minimal"}, timeout=20))

    def delete(self, place_ids: list[str]) -> None:
        if not place_ids:
            return
        ids = ",".join(f'"{p}"' for p in place_ids)
        self._check(self.s.delete(self.base, params={"place_id": f"in.({ids})"}, headers=self.h, timeout=20))


def get_store():
    url, key = os.getenv("SUPABASE_URL", ""), os.getenv("SUPABASE_KEY", "")
    if url and key:
        return SupabaseStore(url, key)
    from .core import DATA_DIR
    return SQLiteStore(Path(DATA_DIR) / "tracker.db")
