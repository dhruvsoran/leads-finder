"""No-Website Lead Finder — Streamlit UI.  Run:  streamlit run app.py"""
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

st.set_page_config(page_title="No-Website Lead Finder", page_icon="🔎", layout="wide")
# Optional password gate for deployed copies: set APP_PASSWORD in secrets/.env
_app_pw = os.getenv("APP_PASSWORD", "")
if _app_pw and not st.session_state.get("authed"):
    st.title("🔒 Lead Finder")
    if st.text_input("Password", type="password") == _app_pw:
        st.session_state["authed"] = True
        st.rerun()
    st.stop()

st.title("🔎 No-Website Lead Finder")
st.caption("Finds local businesses on Google Maps that have no website (or only a Facebook/"
           "Instagram page), so you can pitch them a demo site.")

# ---------------------------------------------------------------- sidebar
with st.sidebar:
    st.header("Settings")
    server_key = os.getenv("GOOGLE_PLACES_API_KEY", "")
    if server_key:
        # never send the server-side key to the browser
        st.success("API key loaded from server settings", icon="🔑")
        api_key = server_key
    else:
        api_key = st.text_input("Google Places API key", type="password",
                                help="Or put it in .env / Streamlit secrets as GOOGLE_PLACES_API_KEY")
    region = st.text_input("Country code (bias)", value=os.getenv("REGION_CODE", "AU"),
                           help="2-letter code: IN, AU, US, GB, CA, NZ, AE… Biases results to that country, "
                                "reads local phone numbers, and picks directories (IN → JustDial/Sulekha/IndiaMART).")
    free_cap = st.number_input("Free requests / month", value=int(os.getenv("FREE_CAP", "1000")),
                               help="Text Search Enterprise: 1,000 free/month (global billing), "
                                    "7,000 (India billing).")
    used = month_usage()
    st.progress(min(used / max(free_cap, 1), 1.0), text=f"Used this month: {used} / {free_cap}")
    st.divider()
    your_name = st.text_input("Your name (for pitch)", value=os.getenv("YOUR_NAME", "Dhruv"))
    pitch = st.text_area("WhatsApp pitch template", value=DEFAULT_PITCH, height=200,
                         help="Placeholders: {name} {area} {your_name} {demo_link}")

# ---------------------------------------------------------------- inputs
c1, c2 = st.columns([1, 1])
with c1:
    category = st.text_input("Business category", placeholder="carpenter, panel beater, bridal shop…")
    max_pages = st.slider("Pages per location (20 results each, 1 request each)", 1, 3, 3)
    include_weak = st.checkbox("Also include weak websites (Wix/Weebly/dead Google sites)", value=True)
    hide_done = st.checkbox("Hide businesses I've already exported", value=True)
with c2:
    locations_txt = st.text_area(
        "Locations — one per line",
        placeholder="Shastri Nagar, Meerut\nAbu Lane, Meerut\nBelconnen ACT",
        height=150,
        help="Google returns max 60 results per search, so list suburbs instead of one big city.")

locations = [l for l in locations_txt.splitlines() if l.strip()]
est = len(locations) * max_pages
st.caption(f"Max cost of this run: **{est} request(s)** (fewer if a suburb has <60 results).")

if st.button("Find leads", type="primary", disabled=not (api_key and category and locations)):
    bar = st.progress(0.0, text="Starting…")

    def prog(i, n, q):
        bar.progress(i / n, text=f"Searching: {q}")

    try:
        leads, stats = find_leads(api_key, category, locations, max_pages, include_weak,
                                  region or None, load_exported_ids() if hide_done else set(),
                                  progress=prog)
    except PlacesAPIError as e:
        st.error(str(e))
        st.stop()
    bar.progress(1.0, text="Done")
    add_usage(stats["requests"])
    st.session_state["rows"] = leads_to_rows(leads)
    st.session_state["stats"] = stats
    st.rerun()

# ---------------------------------------------------------------- results
if "rows" in st.session_state:
    rows, stats = st.session_state["rows"], st.session_state["stats"]
    m = st.columns(5)
    m[0].metric("Businesses scanned", stats["scanned"])
    m[1].metric("Have a website", stats["has_website"])
    m[2].metric("🎯 Leads", stats["leads"])
    m[3].metric("Skipped (already exported)", stats["already_exported"])
    m[4].metric("API requests used", stats["requests"])

    if not rows:
        st.info("No leads. Try other suburbs or a related category (e.g. 'cabinet maker').")
        st.stop()

    demo_base = st.text_input("Demo link for the pitch (optional — you can paste per lead later)", "")
    df = pd.DataFrame(rows)
    df["whatsapp_pitch"] = [pitch_link(r, pitch, your_name, demo_base) for r in rows]

    f1, f2 = st.columns(2)
    only_wa = f1.checkbox("Only leads with a WhatsApp-able mobile", value=False)
    status_pick = f2.multiselect("Website status", ["none", "social_only", "weak_website"],
                                 default=["none", "social_only", "weak_website"])
    view = df[df["website_status"].isin(status_pick)]
    if only_wa:
        view = view[view["whatsapp_link"] != ""]

    cols = ["lead_score", "name", "area", "phone", "phone_type", "whatsapp_pitch", "website_status",
            "existing_link", "rating", "reviews", "maps_link", "email_search_link",
            "facebook_search_link", "directory_1", "directory_2", "directory_3", "address", "category"]
    st.dataframe(
        view[cols], hide_index=True, width="stretch", height=520,
        column_config={
            "lead_score": st.column_config.ProgressColumn("Score", min_value=0, max_value=100, format="%d"),
            "whatsapp_pitch": st.column_config.LinkColumn("WhatsApp", display_text="Open chat ↗"),
            "existing_link": st.column_config.LinkColumn("Current link"),
            "maps_link": st.column_config.LinkColumn("Maps", display_text="Maps ↗"),
            "email_search_link": st.column_config.LinkColumn("Find email", display_text="Search ↗"),
            "facebook_search_link": st.column_config.LinkColumn("Facebook", display_text="Search ↗"),
            **{f"directory_{i}": st.column_config.LinkColumn(
                f"Directory {i}", display_text=r"site%3A([a-z0-9.\-]+)") for i in (1, 2, 3)},
        })

    # exports
    out = view.drop(columns=["whatsapp_pitch"]).assign(status="new", demo_link="", notes="")
    d1, d2, d3 = st.columns(3)
    fname = f"leads_{category.replace(' ', '-')}" if category else "leads"
    d1.download_button("⬇️ CSV", out.to_csv(index=False).encode(), f"{fname}.csv", "text/csv")
    buf = io.BytesIO()
    out.to_excel(buf, index=False)
    d2.download_button("⬇️ Excel", buf.getvalue(), f"{fname}.xlsx")
    if d3.button("✅ Mark these as exported"):
        mark_exported(view["place_id"].tolist())
        st.success(f"{len(view)} businesses will be skipped in future searches.")
