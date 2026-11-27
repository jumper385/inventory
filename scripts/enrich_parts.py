"""Backfill part details and vendor parts from the vendor APIs.

    python scripts/enrich_parts.py                  # every part with an MPN
    python scripts/enrich_parts.py --dry-run        # show what would change, write nothing

One keyword search per configured vendor per part, so a full run costs
parts x vendors API calls (free Mouser keys are rate-limited).
Writes to INVENTORY_DB (inventory.sqlite3) unless --db says otherwise.
"""

import argparse
import sys
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # allow `python scripts/...`
from core import db, vendor  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--db", help=f"database to enrich (default: {db.DB_PATH})")
    parser.add_argument("--dry-run", action="store_true",
                        help="print the changes, then roll them back")
    args = parser.parse_args()
    with closing(db.connect(args.db)) as conn:
        db.init_db(conn)
        parts = conn.execute(
            "SELECT id, name FROM part WHERE mpn IS NOT NULL ORDER BY id").fetchall()
        for part in parts:
            note = vendor.enrich_part(conn, part["id"])
            print(f"part {part['id']:>3} {part['name']}: {note or 'no exact MPN match'}")
        if args.dry_run:
            conn.rollback()
            print("dry run: rolled back")
        else:
            conn.commit()
            print(f"committed ({len(parts)} parts)")


if __name__ == "__main__":
    main()
