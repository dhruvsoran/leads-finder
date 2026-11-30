"""Lead Finder: find local businesses with no website.   Run:  streamlit run app.py

Branding and settings come from .env / Streamlit secrets:
  APP_NAME, APP_TAGLINE, GOOGLE_PLACES_API_KEY, APP_PASSWORD, ADMIN_PASSWORD,
  REGION_CODE, FREE_CAP, YOUR_NAME
Admin panel (usage meter, limits): open the app with  ?admin=1  in the URL.
"""
import io
import os

import pandas as pd
import streamlit as st

from leadfinder.core import (DEFAULT_PITCH, PlacesAPIError, add_usage, find_leads,
                             leads_to_rows, load_exported_ids, mark_exported,
                             month_usage, pitch_link)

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

st.set_page_config(page_title=APP_NAME, page_icon="📍", layout="wide",
                   initial_sidebar_state="collapsed")

st.markdown("""
<style>
#MainMenu, footer, [data-testid="stSidebarCollapsedControl"] {visibility: hidden;}
.block-container {padding-top: 3rem; max-width: 1200px;}
.hero {padding: 2.2rem 2rem; border-radius: 18px; margin-bottom: 1.5rem;
       background: linear-gradient(135deg, #4f46e5 0%, #7c3aed 55%, #db2777 100%); color: #fff;}
.hero h1 {color: #fff; font-size: 2.4rem; margin: 0 0 .3rem 0; padding: 0;}
.hero p {color: rgba(255,255,255,.9); font-size: 1.1rem; margin: 0;}
.chips {margin-top: 1rem; display: flex; gap: .5rem; flex-wrap: wrap;}
.chip {background: rgba(255,255,255,.18); padding: .3rem .8rem; border-radius: 999px; font-size: .85rem;}
.step {font-weight: 600; opacity: .7; font-size: .8rem; letter-spacing: .08em; text-transform: uppercase;}
div[data-testid="stMetric"] {border: 1px solid rgba(128,128,128,.25); border-radius: 14px; padding: .8rem 1rem;}
.stButton > button[kind="primary"], .stFormSubmitButton > button {width: 100%; height: 3rem;
       font-size: 1.05rem; border-radius: 12px;}
.foot {text-align: center; opacity: .55; font-size: .8rem; margin-top: 3rem;}
</style>""", unsafe_allow_html=True)

# ------------------------------------------------------------------ access gate
_app_pw = os.getenv("APP_PASSWORD", "")
if _app_pw and not st.session_state.get("authed"):
    st.markdown(f'<div class="hero"><h1>📍 {APP_NAME}</h1><p>{TAGLINE}</p></div>',
                unsafe_allow_html=True)
    c = st.columns([1, 1, 1])[1]
    with c:
        pw = st.text_input("Access code", type="password", placeholder="Enter access code")
        if pw:
            if pw == _app_pw:
                st.session_state["authed"] = True
                st.rerun()
            st.error("Wrong access code")
    st.stop()

# ------------------------------------------------------------------ admin panel (?admin=1)
server_key = os.getenv("GOOGLE_PLACES_API_KEY", "")
api_key = server_key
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
            st.caption("Usage resets on cloud restarts; check Google Cloud billing for exact numbers.")
            if not server_key:
                api_key = st.text_input("Google Places API key", type="password")

if not api_key:
    st.error("This app isn't configured yet: add GOOGLE_PLACES_API_KEY to the app's secrets "
             "(Streamlit Cloud → Manage app → Settings → Secrets).")
    st.stop()

# ------------------------------------------------------------------ hero
st.markdown(f"""
<div class="hero"><h1>📍 {APP_NAME}</h1><p>{TAGLINE}</p>
<div class="chips"><span class="chip">🔎 Live Google Maps data</span>
<span class="chip">🌐 No-website & Facebook-only businesses</span>
<span class="chip">💬 One-click WhatsApp pitch</span><span class="chip">📥 Excel export</span></div></div>
""", unsafe_allow_html=True)

# ------------------------------------------------------------------ search form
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
    with st.expander("More options"):
        include_weak = st.checkbox("Include businesses with a weak website (free Wix/Weebly or dead Google site)",
                                   value=True)
        hide_done = st.checkbox("Hide businesses I've already exported", value=True)
    submitted = st.form_submit_button("🔍 Find businesses", type="primary")

locations = [l for l in locations_txt.splitlines() if l.strip()]
if submitted:
    if not category.strip() or not locations:
        st.warning("Enter a business type and at least one area.")
    else:
        with st.status(f"Searching {len(locations)} area(s)…", expanded=False) as status:
            def prog(i, n, q):
                status.update(label=f"Searching {i + 1}/{n}: {q}")
            try:
                leads, stats = find_leads(api_key, category.strip(), locations, DEPTH[depth],
                                          include_weak, COUNTRIES[country] or None,
                                          load_exported_ids() if hide_done else set(), progress=prog)
            except PlacesAPIError as e:
                status.update(label="Search failed", state="error")
                st.error("The search service returned an error. If this keeps happening, contact the "
                         f"app owner.\n\nDetails: {e}")
                st.stop()
            status.update(label=f"Done: {stats['leads']} businesses without a website", state="complete")
        add_usage(stats["requests"])
        st.session_state.update(rows=leads_to_rows(leads), stats=stats, category=category.strip())

# ------------------------------------------------------------------ results
if "rows" in st.session_state:
    rows, stats = st.session_state["rows"], st.session_state["stats"]
    st.markdown('<div class="step">Step 2 · Your leads</div>', unsafe_allow_html=True)
    m = st.columns(4)
    m[0].metric("Businesses checked", stats["scanned"])
    m[1].metric("Already have a website", stats["has_website"])
    m[2].metric("🎯 No website", stats["leads"])
    m[3].metric("With WhatsApp number", sum(1 for r in rows if r["whatsapp_link"]))

    if not rows:
        st.info("No businesses without a website found. Try nearby areas or a similar business type "
                "(e.g. 'furniture shop' instead of 'carpenter').")
    else:
        with st.expander("💬 Customise your WhatsApp message"):
            o1, o2 = st.columns(2)
            your_name = o1.text_input("Your name", value=os.getenv("YOUR_NAME", ""))
            demo_link = o2.text_input("Demo website link", placeholder="https://…")
            pitch = st.text_area("Message", value=DEFAULT_PITCH, height=150,
                                 help="Placeholders: {name} {area} {your_name} {demo_link}")
        df = pd.DataFrame(rows)
        df["whatsapp_pitch"] = [pitch_link(r, pitch, your_name or "me", demo_link) for r in rows]
        label = {"none": "No website", "social_only": "Social/directory only",
                 "weak_website": "Weak website"}
        df["website"] = df["website_status"].map(label)

        f1, f2 = st.columns([1, 2])
        only_wa = f1.toggle("Only with WhatsApp number")
        status_pick = f2.multiselect("Show", list(label.values()), default=list(label.values()))
        view = df[df["website"].isin(status_pick)]
        if only_wa:
            view = view[view["whatsapp_link"] != ""]

        cols = ["lead_score", "name", "area", "phone", "whatsapp_pitch", "website", "existing_link",
                "rating", "reviews", "maps_link", "directory_1", "directory_2", "directory_3",
                "email_search_link", "facebook_search_link", "address"]
        st.dataframe(
            view[cols], hide_index=True, width="stretch", height=min(600, 40 + 35 * max(len(view), 1)),
            column_config={
                "lead_score": st.column_config.ProgressColumn("Lead score", min_value=0, max_value=100,
                                                              format="%d", help="Higher = better prospect"),
                "name": st.column_config.TextColumn("Business", width="medium"),
                "area": "Area", "phone": "Phone", "website": "Website",
                "whatsapp_pitch": st.column_config.LinkColumn("WhatsApp", display_text="💬 Send pitch"),
                "existing_link": st.column_config.LinkColumn("Current page"),
                "rating": st.column_config.NumberColumn("Rating", format="%.1f ⭐"),
                "reviews": "Reviews",
                "maps_link": st.column_config.LinkColumn("Maps", display_text="📍 Open"),
                **{f"directory_{i}": st.column_config.LinkColumn(
                    f"Directory {i}", display_text=r"site%3A([a-z0-9.\-]+)") for i in (1, 2, 3)},
                "email_search_link": st.column_config.LinkColumn("Email", display_text="✉️ Find"),
                "facebook_search_link": st.column_config.LinkColumn("Facebook", display_text="Find"),
                "address": "Address",
            })

        out = view.drop(columns=["whatsapp_pitch", "website"]).assign(status="new", demo_link="", notes="")
        cat = st.session_state.get("category", "leads").replace(" ", "-")
        d1, d2, d3 = st.columns(3)
        buf = io.BytesIO()
        out.to_excel(buf, index=False)
        d1.download_button("📥 Download Excel", buf.getvalue(), f"{cat}-leads.xlsx", width="stretch")
        d2.download_button("📄 Download CSV", out.to_csv(index=False).encode(), f"{cat}-leads.csv",
                           "text/csv", width="stretch")
        if d3.button("✅ Mark as contacted (hide next time)", width="stretch"):
            mark_exported(view["place_id"].tolist())
            st.toast(f"{len(view)} businesses will be hidden in future searches")

st.markdown(f'<div class="foot">{APP_NAME} · Business data © Google</div>', unsafe_allow_html=True)
