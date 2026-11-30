"""Batch / scriptable version.

Example:
  python cli.py -c "carpenter" -l "Belconnen ACT" -l "Tuggeranong ACT" --region AU -o leads.csv
  python cli.py -c "panel beater" --locations-file suburbs.txt --region AU -o leads.xlsx --only-whatsapp
"""
import argparse
import os
import sys

import pandas as pd

from leadfinder.core import (PlacesAPIError, add_usage, find_leads, leads_to_rows,
                             load_exported_ids, mark_exported)


def main() -> int:
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:
        pass
    p = argparse.ArgumentParser(description="Find businesses with no website")
    p.add_argument("-c", "--category", required=True)
    p.add_argument("-l", "--location", action="append", default=[])
    p.add_argument("--locations-file", help="text file, one location per line")
    p.add_argument("--region", default=os.getenv("REGION_CODE", "AU"))
    p.add_argument("--pages", type=int, default=3, help="1-3 (20 results per page)")
    p.add_argument("--no-weak", action="store_true", help="exclude Wix/Weebly/dead Google sites")
    p.add_argument("--only-whatsapp", action="store_true")
    p.add_argument("--include-exported", action="store_true")
    p.add_argument("--mark-exported", action="store_true", help="skip these leads in future runs")
    p.add_argument("--verify", action="store_true", help="double-check no-website leads (domains + web search)")
    p.add_argument("--audit", action="store_true", help="also find businesses with dead/bad websites")
    p.add_argument("-o", "--out", default="leads.csv")
    a = p.parse_args()

    key = os.getenv("GOOGLE_PLACES_API_KEY")
    if not key:
        print("Set GOOGLE_PLACES_API_KEY in .env or the environment", file=sys.stderr)
        return 2
    locs = list(a.location)
    if a.locations_file:
        with open(a.locations_file, encoding="utf-8") as f:
            locs += [l.strip() for l in f if l.strip()]
    if not locs:
        print("Give at least one --location", file=sys.stderr)
        return 2

    try:
        leads, stats = find_leads(
            key, a.category, locs, a.pages, not a.no_weak, a.region,
            set() if a.include_exported else load_exported_ids(),
            progress=lambda msg: print(msg, file=sys.stderr),
            verify_no_website=a.verify, audit_websites=a.audit,
            serper_key=os.getenv("SERPER_API_KEY") or None)
    except PlacesAPIError as e:
        print(e, file=sys.stderr)
        return 1
    total = add_usage(stats["requests"])

    df = pd.DataFrame(leads_to_rows(leads))
    if a.only_whatsapp and not df.empty:
        df = df[df["whatsapp_link"] != ""]
    df = df.assign(status="new", demo_link="", notes="") if not df.empty else df
    (df.to_excel if a.out.endswith(".xlsx") else df.to_csv)(a.out, index=False)
    if a.mark_exported and not df.empty:
        mark_exported(df["place_id"].tolist())

    print(f"Scanned {stats['scanned']} | with website {stats['has_website']} | "
          f"leads {len(df)} -> {a.out} | requests {stats['requests']} (month total {total})",
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
