# No-Website Lead Finder

Enter a **business category** and **locations**, and the tool searches Google Maps (via Google's official Places API) and lists businesses that:

- have **no website**, or
- list only a **Facebook / Instagram / Linktree / directory** page as their "website", or
- (optional) have a **weak website**: Wix/Weebly free sites, or old `*.business.site` Google sites, which Google shut down in 2024 so those links are now dead

Works for **India** (set country `IN`) and overseas (`AU`, `US`, `GB`, `CA`, `NZ`, `AE`, …).

For each lead you get: name, address, suburb, phone, **phone type (mobile/landline)**, a **WhatsApp link with your pitch pre-filled**, rating, review count, Google Maps link, one-click "find email" and "find Facebook page" searches, and **3 directory links** (India: JustDial, Sulekha, IndiaMART · Australia: Yellow Pages, True Local, Hotfrog · US: Yellow Pages, Yelp, BBB · UK: Yell, Yelp, Checkatrade), each a one-click search for that business's listing, and a **lead score** (0–100).

A business whose only "website" is its JustDial / Sulekha / IndiaMART / Zomato page counts as a lead.

### Accuracy features
- **✅ Double-check "no website":** Google often doesn't list a site the business actually has. For each no-website lead the app tries its likely domains (`sharmafurniture.in`, `.com`, `.co.in`…) and opens any that exist. A domain only counts if the page shows the business's **phone number or name**, so unrelated or parked domains are ignored. With `SERPER_API_KEY` set it also does a web search. Leads get **✅ Confirmed** or **⚠️ Site found** (hidden by default).
- **🛠️ Dead & bad websites:** businesses that *do* list a website are checked too. **Website down/expired** (domain gone, server down, error page, parked/for-sale, suspended hosting) and **Bad website** (not mobile-friendly, no HTTPS, broken certificate, outdated © year, very slow, just redirects to Facebook) become leads, with the problem listed. They get their own WhatsApp message ("I noticed a problem with your website: …").
- Both checks use plain web requests and **cost no Google quota**. Turn them off under *Accuracy options* for faster searches.

### 📋 Lead tracker
Tick leads → **➕ Add selected** (or *Add all shown*). In **My tracker**:
- Status: New → Messaged → Replied → Interested → Won / Lost
- Setting **Messaged** auto-schedules a **follow-up in 3 days**; due follow-ups show as a 🔔 reminder
- Notes, search, filter, 🗑️ remove, export to Excel
- Businesses already in the tracker are hidden from new searches Export to CSV/Excel with `status / demo_link / notes` columns ready for tracking.

---

## 1. Get a Google Places API key (~10 min, one-time)

1. Go to <https://console.cloud.google.com/>, create a project.
2. **APIs & Services → Library →** enable **"Places API (New)"**.
3. **Billing →** link a billing account (card needed, but you stay inside the free tier — see cost below).
4. **APIs & Services → Credentials → Create credentials → API key.**
   Edit the key → *API restrictions* → restrict to **Places API (New)**.
5. **Set a hard cap** so you can never be charged by surprise:
   **APIs & Services → Places API (New) → Quotas →** set *"Text Search requests per day"* to e.g. **30**.
   (30/day × 30 days ≈ 900 < 1,000 free.)

## 2. Run it

```bash
cd no-website-leads
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env        # then paste your key into .env
streamlit run app.py
```

Opens at http://localhost:8501.

**CLI (batch) version:**

```bash
python cli.py -c "carpenter" --locations-file suburbs_example.txt --region AU -o carpenters.xlsx --only-whatsapp --mark-exported
```

### India tips
- Set **Country code = IN**. Indian mobiles (starting 6–9) get WhatsApp links; landlines (e.g. 0121…) don't.
- Use localities, e.g. `Shastri Nagar, Meerut`, `Abu Lane, Meerut`, `Sector 18, Noida`.
- Categories that often have no website: furniture/carpenter, tailors, coaching centres, salons, sweet shops, hardware stores, clinics, gyms.

### Keep your API key safe
Keep the key only in `.env` (git-ignored), never in code or GitHub. In Google Cloud → Credentials, restrict it to **Places API (New)**. If it has been shared anywhere, delete it and make a new one.

## 3. How to get the most leads per request

- **Google returns max 60 results per search** (3 pages × 20). "carpenter in Sydney" hits that ceiling instantly, so list **suburbs**, one per line.
- Each page = **1 billable request**. 10 suburbs × 3 pages = up to 30 requests.
- Try **synonyms** as separate runs: `carpenter`, `cabinet maker`, `handyman`, `joinery`.
- **Trades are the sweet spot** (panel beaters, carpenters, plumbers, cleaners, mechanics, bridal, beauty salons, cafés in small towns). Regional towns and outer suburbs usually turn up more no-website businesses than city centres.
- **"Mark these as exported"** stores the Place IDs in `data/`, so the same businesses don't come up again next week.

## 4. Lead score (higher = pitch first)

| Signal | Points |
|---|---|
| Mobile number (WhatsApp-able) | +35 (US/CA "mobile or landline": +25, landline: +15) |
| Reviews (up to 50) | up to +30, an active business with real customers |
| Rating ≥ 4.0 | +10, cares about reputation |
| Facebook-only / weak site / none | +15 / +10 / +12 |
| 0 reviews | −10, possibly a dead listing |

## 5. Cost

Asking for `websiteUri` and phone numbers puts every request in Google's **Text Search Enterprise** SKU:

| Billing account | Free requests / month |
|---|---|
| Global pricing | **1,000** |
| India pricing (Indian billing account) | **7,000** |

1,000 requests = up to 20,000 businesses scanned a month for ₹0. The sidebar tracks your monthly usage locally. Set **FREE_CAP=7000** in `.env` if your account is on India pricing (check the SKU names in your Cloud billing report).

## 6. Honest limitations

- **Email:** Google doesn't provide emails, and businesses with no website rarely publish one. Use the **"Find email" / "Facebook"** search links (Facebook "About" pages often list an email), then paste it into the `email` column.
- **WhatsApp:** the tool marks **mobile** numbers and builds `wa.me` links. It does **not** check whether the number is actually on WhatsApp. Bulk-checking registration needs unofficial tools that break WhatsApp's terms.
- **Outreach rules:** message each business individually, say who you are, and include an opt-out (the default pitch has "reply STOP"). Australia's Spam Act and WhatsApp's own spam detection both penalise bulk cold messages. In practice that means 20–30 personal messages a day, not hundreds.
- **Google's terms:** use the export as a working list. Don't build a permanent database of Google content to resell. The `data/` folder keeps only Place IDs, which Google allows you to store indefinitely.

## Deploy free on Streamlit Community Cloud

1. Go to <https://share.streamlit.io>, sign in with GitHub.
2. **Create app → Deploy a public app from GitHub →** repo `dhruvsoran/leads-finder`, branch `main`, main file `app.py`.
3. **Advanced settings → Secrets**, paste:
   ```toml
   GOOGLE_PLACES_API_KEY = "your-key"
   APP_PASSWORD = "pick-a-password"
   REGION_CODE = "IN"
   FREE_CAP = "1000"
   YOUR_NAME = "Dhruv"
   APP_NAME = "LeadScout"          # rename / rebrand freely
   APP_TAGLINE = "Find local businesses without a website, and pitch them one."
   ADMIN_PASSWORD = "admin-pass"   # for the usage panel
   ```
   Admin panel (Google usage meter): open the app URL with `?admin=1` at the end.
4. Deploy. You get a `your-app.streamlit.app` link.
5. Optional: **Share → "Only specific people can view this app"** (free accounts get 1 private app).

Notes: the key stays on the server and is never sent to the browser. `APP_PASSWORD` stops strangers using your Google quota. The local `data/` files (usage counter, exported IDs) reset when the cloud app restarts, so use the Excel export as your record.

## Lead tracker storage (Supabase, free)

Without Supabase the tracker is saved in `data/tracker.db`. That's fine on your laptop, but **on Streamlit Cloud it's wiped on every restart**. To keep it permanently:

1. Create a free project at <https://supabase.com>.
2. **SQL Editor → New query →** paste `supabase_schema.sql` → **Run**.
3. **Project Settings → API Keys:** copy the **Project URL** and the **secret key** (`sb_secret_…`, or the legacy `service_role` key).
4. Add to Streamlit secrets / `.env`:
   ```toml
   SUPABASE_URL = "https://xxxx.supabase.co"
   SUPABASE_KEY = "sb_secret_..."
   ```
   The secret key stays on the server; never put it in the code or GitHub.

Free Supabase projects pause after a period with no activity. If that happens, press *Restore* in the Supabase dashboard; your data is kept.

## Optional: web-search check (Serper)
Sign up at <https://serper.dev> (it has free starter credits) and set `SERPER_API_KEY`. Each no-website lead then costs 1 search. Without it, the domain check still runs.

## Files

```
app.py              Streamlit UI
cli.py              command-line / batch runs
leadfinder/core.py    search, filtering, phone analysis, scoring
leadfinder/verify.py  no-website verification + website audit
leadfinder/store.py   lead tracker (Supabase or local SQLite)
supabase_schema.sql   one-time Supabase table setup
tests/              mocked-API tests  (pytest -q)
data/               local usage counter + exported Place IDs (git-ignored)
```
