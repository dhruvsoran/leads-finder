"""Lead Finder: find local businesses with no website (or a dead/bad one).   Run:  streamlit run app.py

Settings come from .env / Streamlit secrets:
  GOOGLE_PLACES_API_KEY (required), APP_NAME, APP_TAGLINE, APP_PASSWORD, ADMIN_PASSWORD,
  REGION_CODE, FREE_CAP, YOUR_NAME, SERPER_API_KEY (optional), SUPABASE_URL + SUPABASE_KEY (tracker)
Admin panel (usage meter): open the app with  ?admin=1  in the URL.
"""
import io
import os
from datetime import date

import pandas as pd
import streamlit as st

from leadfinder.core import (DEFAULT_PITCH, FIX_PITCH, PlacesAPIError, add_usage, find_leads,
                             leads_to_rows, month_usage, pitch_link)
from leadfinder.store import STATUSES, compute_changes, get_store

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

APP_NAME = os.getenv("APP_NAME", "LeadScout")
TAGLINE = os.getenv("APP_TAGLINE", "Find local businesses without a website, and pitch them one.")
COUNTRIES = {
    "India": "IN", "Australia": "AU", "United States": "US", "United Kingdom": "GB",
    "Canada": "CA", "New Zealand": "NZ", "UAE": "AE", "Singapore": "SG", "South Africa": "ZA",
    "Ireland": "IE", "Germany": "DE", "Other / any": "",
}
DEPTH = {"Quick · 20 per area": 1, "Standard · 40 per area": 2, "Deep · 60 per area": 3}
SITE_LABEL = {"none": "No website", "social_only": "Social/directory only", "weak_website": "Weak website",
              "dead_website": "Website down/expired", "bad_website": "Bad website"}
CHECK_LABEL = {"verified": "✅ Confirmed", "possible_site": "⚠️ Site found", "not_checked": ""}

st.set_page_config(page_title=APP_NAME, page_icon="📍", layout="wide", initial_sidebar_state="collapsed")
st.markdown("""
<style>
#MainMenu, footer, [data-testid="stSidebarCollapsedControl"] {visibility: hidden;}
.block-container {padding-top: 3rem; max-width: 1240px;}
.hero {padding: 2.2rem 2rem; border-radius: 18px; margin-bottom: 1.2rem;
       background: linear-gradient(135deg, #4f46e5 0%, #7c3aed 55%, #db2777 100%); color: #fff;}
.hero h1 {color: #fff; font-size: 2.4rem; margin: 0 0 .3rem 0; padding: 0;}
.hero p {color: rgba(255,255,255,.9); font-size: 1.1rem; margin: 0;}
.chips {margin-top: 1rem; display: flex; gap: .5rem; flex-wrap: wrap;}
.chip {background: rgba(255,255,255,.18); padding: .3rem .8rem; border-radius: 999px; font-size: .85rem;}
.step {font-weight: 600; opacity: .7; font-size: .8rem; letter-spacing: .08em; text-transform: uppercase;
       margin: .6rem 0 .3rem 0;}
div[data-testid="stMetric"] {border: 1px solid rgba(128,128,128,.25); border-radius: 14px; padding: .8rem 1rem;}
.stTabs [data-baseweb="tab"] {font-size: 1.05rem; padding: .6rem 1.2rem;}
.foot {text-align: center; opacity: .55; font-size: .8rem; margin-top: 3rem;}
</style>""", unsafe_allow_html=True)


def hero():
    st.markdown(f'<div class="hero"><h1>📍 {APP_NAME}</h1><p>{TAGLINE}</p>'
                '<div class="chips"><span class="chip">🔎 Live Google Maps data</span>'
                '<span class="chip">✅ Double-checked “no website”</span>'
                '<span class="chip">🛠️ Finds dead & outdated websites</span>'
                '<span class="chip">💬 One-click WhatsApp pitch</span>'
                '<span class="chip">📋 Built-in lead tracker</span></div></div>', unsafe_allow_html=True)


# ------------------------------------------------------------------ access gate
_app_pw = os.getenv("APP_PASSWORD", "")
if _app_pw and not st.session_state.get("authed"):
    hero()
    with st.columns([1, 1, 1])[1]:
        pw = st.text_input("Access code", type="password", placeholder="Enter access code")
        if pw:
            if pw == _app_pw:
                st.session_state["authed"] = True
                st.rerun()
            st.error("Wrong access code")
    st.stop()

# ------------------------------------------------------------------ admin panel (?admin=1)
api_key = os.getenv("GOOGLE_PLACES_API_KEY", "")
free_cap = int(os.getenv("FREE_CAP", "1000"))
if st.query_params.get("admin") == "1":
    admin_pw = os.getenv("ADMIN_PASSWORD", "")
    with st.sidebar:
        st.header("⚙️ Admin")
        if admin_pw and st.text_input("Admin password", type="password") != admin_pw:
            st.caption("Enter the admin password to see usage.")
        else:
            used = month_usage()
            st.metric("Google requests this month", f"{used} / {free_cap}")
            st.progress(min(used / max(free_cap, 1), 1.0))
            st.caption("Counter resets on cloud restarts; Google Cloud billing has exact numbers.")
            st.caption(f"Tracker storage: **{get_store().kind}** · Web search check: "
                       f"**{'on' if os.getenv('SERPER_API_KEY') else 'off'}**")
            if not api_key:
                api_key = st.text_input("Google Places API key", type="password")

if not api_key:
    st.error("This app isn't configured yet: add GOOGLE_PLACES_API_KEY to the app's secrets "
             "(Streamlit Cloud → Manage app → Settings → Secrets).")
    st.stop()

store = get_store()
hero()
tab_find, tab_track = st.tabs(["🔍 Find leads", "📋 My tracker"])

# ================================================================== FIND
with tab_find:
    default_country = next((n for n, c in COUNTRIES.items() if c == os.getenv("REGION_CODE", "IN")), "India")
    with st.form("search"):
        st.markdown('<div class="step">Step 1 · What & where</div>', unsafe_allow_html=True)
        c1, c2 = st.columns([1, 1])
        with c1:
            category = st.text_input("Business type", placeholder="e.g. carpenter, salon, bakery, gym")
            country = st.selectbox("Country", list(COUNTRIES), index=list(COUNTRIES).index(default_country))
            depth = st.radio("Search depth", list(DEPTH), index=2, horizontal=True)
        with c2:
            locations_txt = st.text_area(
                "Areas (one per line)", height=165,
                placeholder="Shastri Nagar, Meerut\nAbu Lane, Meerut\nSector 18, Noida",
                help="Use neighbourhoods or suburbs, not whole cities: each area returns up to 60 businesses.")
        with st.expander("Accuracy options", expanded=False):
            verify = st.checkbox("✅ Double-check that “no website” businesses really have none "
                                 "(slower, more accurate)", value=True)
            audit = st.checkbox("🛠️ Also find businesses whose website is down, expired, not mobile-friendly "
                                "or outdated", value=True)
            include_weak = st.checkbox("Include businesses on free site builders (Wix/Weebly/old Google sites)",
                                       value=True)
            hide_tracked = st.checkbox("Hide businesses already in my tracker", value=True)
        submitted = st.form_submit_button("🔍 Find businesses", type="primary")

    locations = [l for l in locations_txt.splitlines() if l.strip()]
    if submitted:
        if not category.strip() or not locations:
            st.warning("Enter a business type and at least one area.")
        else:
            with st.status("Starting search…", expanded=False) as status:
                try:
                    skip = store.ids() if hide_tracked else set()
                except Exception as e:  # tracker unreachable shouldn't block searching
                    skip = set()
                    st.warning(f"Couldn't read tracker: {e}")
                try:
                    leads, stats = find_leads(
                        api_key, category.strip(), locations, DEPTH[depth], include_weak,
                        COUNTRIES[country] or None, skip,
                        progress=lambda m: status.update(label=m),
                        verify_no_website=verify, audit_websites=audit,
                        serper_key=os.getenv("SERPER_API_KEY") or None)
                except PlacesAPIError as e:
                    status.update(label="Search failed", state="error")
                    st.error(f"The search service returned an error. If this keeps happening, contact the "
                             f"app owner.\n\nDetails: {e}")
                    st.stop()
                status.update(label=f"Done: {stats['leads']} leads found", state="complete")
            add_usage(stats["requests"])
            st.session_state.update(rows=leads_to_rows(leads), stats=stats, category=category.strip())

    if "rows" in st.session_state:
        rows, stats = st.session_state["rows"], st.session_state["stats"]
        st.markdown('<div class="step">Step 2 · Your leads</div>', unsafe_allow_html=True)
        m = st.columns(5)
        m[0].metric("Businesses checked", stats["scanned"])
        m[1].metric("🎯 No website", sum(1 for r in rows if r["website_status"] in ("none", "social_only", "weak_website")
                                        and r["verification"] != "possible_site"))
        m[2].metric("🛠️ Dead / bad website", stats.get("dead_websites", 0) + stats.get("bad_websites", 0))
        m[3].metric("⚠️ Hidden website found", stats.get("possible_site", 0),
                    help="Google showed no website, but we found one. These are hidden by default.")
        m[4].metric("💬 With WhatsApp", sum(1 for r in rows if r["whatsapp_link"]))

        if not rows:
            st.info("No leads found. Try nearby areas or a similar business type "
                    "(e.g. 'furniture shop' instead of 'carpenter').")
        else:
            with st.expander("💬 Customise your WhatsApp messages"):
                o1, o2 = st.columns(2)
                your_name = o1.text_input("Your name", value=os.getenv("YOUR_NAME", ""))
                demo_link = o2.text_input("Demo / portfolio link", placeholder="https://…")
                p1, p2 = st.columns(2)
                pitch = p1.text_area("Message for businesses with no website", value=DEFAULT_PITCH, height=170,
                                     help="Placeholders: {name} {area} {your_name} {demo_link}")
                fix_pitch = p2.text_area("Message for businesses with a dead/bad website", value=FIX_PITCH,
                                         height=170, help="Extra placeholder: {issue}")
            df = pd.DataFrame(rows)
            df["whatsapp_pitch"] = [pitch_link(r, pitch, your_name or "me", demo_link, fix_pitch) for r in rows]
            df["website"] = df["website_status"].map(SITE_LABEL)
            df["check"] = df["verification"].map(CHECK_LABEL)

            f1, f2, f3 = st.columns([1, 1, 2])
            only_wa = f1.toggle("Only with WhatsApp")
            show_found = f2.toggle("Show ‘site found’ ones",
                                   help="Businesses where we found a website that Google didn't list")
            status_pick = f3.multiselect("Show", list(SITE_LABEL.values()), default=list(SITE_LABEL.values()))
            view = df[df["website"].isin(status_pick)]
            if only_wa:
                view = view[view["whatsapp_link"] != ""]
            if not show_found:
                view = view[view["verification"] != "possible_site"]
            view = view.reset_index(drop=True)

            cols = ["lead_score", "name", "area", "phone", "whatsapp_pitch", "website", "check", "website_issues",
                    "existing_link", "found_site", "rating", "reviews", "maps_link", "directory_1", "directory_2",
                    "directory_3", "email_search_link", "address"]
            st.caption("Tick rows on the left to add them to your tracker.")
            sel = st.dataframe(
                view[cols], hide_index=True, width="stretch", height=min(620, 40 + 35 * max(len(view), 1)),
                on_select="rerun", selection_mode="multi-row", key="results_table",
                column_config={
                    "lead_score": st.column_config.ProgressColumn("Score", min_value=0, max_value=100, format="%d",
                                                                  help="Higher = better prospect"),
                    "name": st.column_config.TextColumn("Business", width="medium"),
                    "area": "Area", "phone": "Phone", "website": "Website", "check": "Check",
                    "website_issues": st.column_config.TextColumn("Website problems", width="large"),
                    "whatsapp_pitch": st.column_config.LinkColumn("WhatsApp", display_text="💬 Send pitch"),
                    "existing_link": st.column_config.LinkColumn("Listed link"),
                    "found_site": st.column_config.LinkColumn("Site we found"),
                    "rating": st.column_config.NumberColumn("Rating", format="%.1f ⭐"),
                    "reviews": "Reviews",
                    "maps_link": st.column_config.LinkColumn("Maps", display_text="📍 Open"),
                    **{f"directory_{i}": st.column_config.LinkColumn(
                        f"Directory {i}", display_text=r"site%3A([a-z0-9.\-]+)") for i in (1, 2, 3)},
                    "email_search_link": st.column_config.LinkColumn("Email", display_text="✉️ Find"),
                    "address": "Address",
                })
            picked = view.iloc[sel.selection.rows] if sel and sel.selection.rows else view.iloc[0:0]

            b1, b2, b3, b4 = st.columns(4)
            if b1.button(f"➕ Add selected ({len(picked)})", disabled=picked.empty, width="stretch"):
                n = store.add(picked.to_dict("records"))
                st.toast(f"Added {n} new lead(s) to your tracker")
            if b2.button(f"➕ Add all shown ({len(view)})", width="stretch"):
                n = store.add(view.to_dict("records"))
                st.toast(f"Added {n} new lead(s) to your tracker")
            out = view.drop(columns=["whatsapp_pitch", "website", "check"])
            cat = st.session_state.get("category", "leads").replace(" ", "-")
            buf = io.BytesIO()
            out.to_excel(buf, index=False)
            b3.download_button("📥 Excel", buf.getvalue(), f"{cat}-leads.xlsx", width="stretch")
            b4.download_button("📄 CSV", out.to_csv(index=False).encode(), f"{cat}-leads.csv", "text/csv",
                               width="stretch")

# ================================================================== TRACKER
with tab_track:
    try:
        tracked = store.all()
    except Exception as e:
        st.error(f"Couldn't load the tracker: {e}")
        tracked = []
    if not tracked:
        st.info("Your tracker is empty. Find leads, tick the ones you like and press **➕ Add selected**.")
    else:
        tdf = pd.DataFrame(tracked)
        for c in ("notes", "website_issues", "whatsapp_link", "maps_link", "phone", "area", "website_status",
                  "follow_up", "lead_score"):
            if c not in tdf:
                tdf[c] = None
        fu = pd.to_datetime(tdf["follow_up"], errors="coerce")
        tdf["follow_up"] = pd.Series([d.date() if pd.notna(d) else None for d in fu], dtype="object")
        tdf["status"] = tdf["status"].fillna("New")
        tdf["notes"] = tdf["notes"].fillna("")
        today = date.today()
        is_due = [bool(d and d <= today) for d in tdf["follow_up"]]
        due = tdf[pd.Series(is_due, index=tdf.index) & ~tdf["status"].isin(["Won", "Lost"])]

        m = st.columns(6)
        m[0].metric("Total", len(tdf))
        for i, s in enumerate(["New", "Messaged", "Replied", "Interested", "Won"], start=1):
            m[i].metric(s, int((tdf["status"] == s).sum()))
        if len(due):
            st.warning(f"🔔 {len(due)} follow-up(s) due: " + ", ".join(due["name"].astype(str).head(8)))

        f1, f2 = st.columns([2, 1])
        show = f1.multiselect("Status", STATUSES, default=[s for s in STATUSES if s != "Lost"])
        q = f2.text_input("Search", placeholder="name or area")
        tv = tdf[tdf["status"].isin(show)]
        if q:
            tv = tv[tv["name"].str.contains(q, case=False, na=False) | tv["area"].str.contains(q, case=False, na=False)]
        tv = tv.assign(website=tv["website_status"].map(SITE_LABEL).fillna(""), remove=False).reset_index(drop=True)

        cols = ["status", "follow_up", "notes", "name", "phone", "whatsapp_link", "area", "website",
                "website_issues", "maps_link", "lead_score", "remove", "place_id"]
        edited = st.data_editor(
            tv[cols], hide_index=True, width="stretch", key="tracker_editor",
            height=min(640, 40 + 35 * max(len(tv), 1)),
            disabled=[c for c in cols if c not in ("status", "follow_up", "notes", "remove")],
            column_config={
                "status": st.column_config.SelectboxColumn("Status", options=STATUSES, required=True),
                "follow_up": st.column_config.DateColumn("Follow up", format="DD MMM"),
                "notes": st.column_config.TextColumn("Notes", width="medium"),
                "name": st.column_config.TextColumn("Business", width="medium"),
                "phone": "Phone", "area": "Area", "website": "Website",
                "website_issues": "Website problems",
                "whatsapp_link": st.column_config.LinkColumn("WhatsApp", display_text="💬 Chat"),
                "maps_link": st.column_config.LinkColumn("Maps", display_text="📍"),
                "lead_score": st.column_config.NumberColumn("Score"),
                "remove": st.column_config.CheckboxColumn("🗑️"),
                "place_id": None,
            })

        s1, s2, _ = st.columns([1, 1, 2])
        if s1.button("💾 Save changes", type="primary", width="stretch"):
            updates, removes = compute_changes(tv[cols].to_dict("records"), edited.to_dict("records"))
            try:
                if removes:
                    store.delete(removes)
                for pid, changes in updates.items():
                    store.update(pid, changes)
                st.toast(f"Saved: {len(updates)} updated, {len(removes)} removed")
            except Exception as e:
                st.error(f"Couldn't save: {e}")
            st.rerun()
        xb = io.BytesIO()
        tdf.to_excel(xb, index=False)
        s2.download_button("📥 Export tracker", xb.getvalue(), "lead-tracker.xlsx", width="stretch")
        if store.kind == "local":
            st.caption("Tracker is saved on this computer. On Streamlit Cloud, connect Supabase (see README) "
                       "so it survives restarts.")

st.markdown(f'<div class="foot">{APP_NAME} · Business data © Google</div>', unsafe_allow_html=True)
