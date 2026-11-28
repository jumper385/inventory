"""Vendor API search -> part details as Offers, regardless of vendor.

To add a vendor, write `core/vendor/<vendor>.py` exposing `configured()` and
`search(query, limit) -> list[Offer]`, and add it to VENDORS. Each vendor module owns its
HTTP and turns the vendor's response into Offers; the vendor's raw product JSON is kept on
`Offer.raw` so the metadata can be audited against the source later.

API keys come from environment variables (see each vendor module), never the repo.
`search` silently skips vendors that aren't configured. Nothing is read at import.
"""

import sqlite3

from dotenv import load_dotenv

from core import records, stock
from core.vendor import digikey, mouser
from core.vendor.record import Offer

load_dotenv()

VENDORS = (digikey, mouser)

__all__ = ["Offer", "VENDORS", "enrich_part", "search"]


def search(query: str, limit: int = 10) -> list[Offer]:
    """Part details for a keyword / MPN from every configured vendor."""
    return [offer for vendor in VENDORS if vendor.configured()
            for offer in vendor.search(query, limit)]


def enrich_part(conn: sqlite3.Connection, part_id: int,
                vendor_name: str | None = None) -> str | None:
    """Fill a part's gaps from the vendor APIs: missing description / manufacturer, and a
    vendor_part per vendor whose catalogue has the exact MPN. Prefers vendor_name's offer.
    Parts flagged no_enrich (generic parts) are never touched, not even searched.
    Returns a note on what changed, None on no match. API problems come back as the note
    text instead of raising - enriching must never undo the write that triggered it."""
    part = records.get(conn, "part", part_id)
    if part["no_enrich"]:
        return "no_enrich set"
    if not part["mpn"]:
        return None
    try:
        exact = [offer for offer in search(part["mpn"])
                 if (offer.mpn or "").upper() == part["mpn"].upper()]
    except Exception as error:
        return f"vendor search failed: {error}"
    if not exact:
        return None
    exact.sort(key=lambda offer: offer.vendor != vendor_name)
    notes = []
    gaps = {field: getattr(exact[0], field) for field in ("manufacturer", "description")
            if part[field] is None and getattr(exact[0], field)}
    if gaps:
        try:
            stock.update_part(conn, part_id, gaps)
            notes.append(f"part {', '.join(gaps)}")
        except sqlite3.IntegrityError:
            pass  # another part already holds this (manufacturer, mpn)
    for offer in exact:
        if not offer.vendor_pn or conn.execute(
                "SELECT 1 FROM vendor_part WHERE part_id = ? AND vendor = ?",
                (part_id, offer.vendor)).fetchone():
            continue
        try:
            stock.create_vendor_part(conn, part_id, offer.vendor, offer.vendor_pn, url=offer.url)
            notes.append(f"{offer.vendor} {offer.vendor_pn}")
        except sqlite3.IntegrityError:
            notes.append(f"{offer.vendor} {offer.vendor_pn} is on another part")
    return ", ".join(notes) or None
