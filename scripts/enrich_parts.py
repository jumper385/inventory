"""Backfill part details and vendor parts from the vendor APIs, through the running server.

    python scripts/enrich_parts.py                              # every part with an MPN
    python scripts/enrich_parts.py --dry-run                    # show what would change
    python scripts/enrich_parts.py --url http://192.168.1.10:8000

The server does the searching and writing (POST /vendors/enrich/{id}); this script just walks
GET /parts. One keyword search per configured vendor per part, so a full run costs
parts x vendors API calls (free Mouser keys are rate-limited).
"""

import argparse
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # allow `python scripts/...`


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--url", default="http://127.0.0.1:8000",
                        help="base URL of the running inventory server")
    parser.add_argument("--dry-run", action="store_true",
                        help="the server computes the changes, then rolls them back")
    args = parser.parse_args()
    http = httpx.Client(base_url=args.url.rstrip("/"), timeout=60)
    parts, offset = [], 0
    while True:
        page = http.get("/parts", params={"limit": 1000, "offset": offset})
        page.raise_for_status()
        if not (batch := page.json()):
            break
        parts += batch
        offset += len(batch)
    count = 0
    for part in parts:
        if not part["mpn"] or part["no_enrich"]:
            continue
        count += 1
        note = http.post(f"/vendors/enrich/{part['id']}",
                         params={"dry_run": args.dry_run}).json()["note"]
        print(f"part {part['id']:>3} {part['name']}: {note or 'up to date / no match'}")
    print(f"{'dry run: rolled back' if args.dry_run else 'committed'} ({count} parts)")


if __name__ == "__main__":
    main()
