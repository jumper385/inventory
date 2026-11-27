"""Vendor label scan -> part, vendor part and lot.

`plan` previews what a scan would do without writing; `receive` does it. Matching order:
the vendor part (vendor + vendor PN), then the part's MPN, else a new part named by its MPN.
A label already stored on a lot (same raw text) is reported as a duplicate and only received
again when the caller says so. New parts, and labels without a vendor PN (Mouser), are
enriched from the vendor APIs (`vendor.enrich_part`); that never blocks the receive.
"""

import sqlite3
from dataclasses import dataclass

from core import records, scanner, stock, vendor
from core.db import LotStatus, LotType
from core.scanner import ScannedPart

# Digi-Key packaging is in the part number suffix: tape & reel, Digi-Reel, cut tape.
_DIGIKEY_PACKAGING = (
    (("TR-ND", "-2-ND", "DKR-ND", "-6-ND"), LotType.REEL),
    (("CT-ND", "-1-ND"), LotType.CUT_TAPE),
)


@dataclass(frozen=True)
class IntakePlan:
    scanned: ScannedPart
    match: str                      # "vendor_part", "mpn" or "new"
    part_id: int | None             # None when a new part would be created
    vendor_part_id: int | None      # None when one would be created, or the label has no vendor PN
    other_part_ids: list[int]       # further parts with the same MPN (possible duplicates)
    lot_type: LotType
    quantity: int | None
    duplicate_lot_ids: list[int]    # lots already holding this exact label


class DuplicateScan(Exception):
    def __init__(self, lot_ids: list[int]):
        super().__init__(f"This label was already received as lot(s) {lot_ids}")
        self.lot_ids = lot_ids


def guess_lot_type(scanned: ScannedPart) -> LotType:
    if scanned.vendor == "digikey" and scanned.vendor_pn:
        for suffixes, lot_type in _DIGIKEY_PACKAGING:
            if scanned.vendor_pn.endswith(suffixes):
                return lot_type
    return LotType.BAG


def _vendor_part(conn: sqlite3.Connection, scanned: ScannedPart,
                 part_id: int | None) -> sqlite3.Row | None:
    """By the label's vendor PN. Labels without one (Mouser) use the part's only vendor
    part from that vendor, if it has exactly one."""
    if scanned.vendor == "other":
        return None
    if scanned.vendor_pn:
        return conn.execute("SELECT * FROM vendor_part WHERE vendor = ? AND vendor_pn = ?",
                            (scanned.vendor, scanned.vendor_pn)).fetchone()
    rows = conn.execute("SELECT * FROM vendor_part WHERE vendor = ? AND part_id = ?",
                        (scanned.vendor, part_id)).fetchall()
    return rows[0] if len(rows) == 1 else None


def received_lots(conn: sqlite3.Connection, payload: str) -> list[int]:
    """Lots received from this exact label text, oldest first."""
    return [row["id"] for row in conn.execute(
        "SELECT id FROM part_lot WHERE raw_scan = ? ORDER BY id", (payload,))]


def plan(conn: sqlite3.Connection, payload: str) -> IntakePlan:
    scanned = scanner.parse(payload)
    if scanned is None:
        raise ValueError("Not a recognised vendor label")
    vendor_part = _vendor_part(conn, scanned, None)
    same_mpn = [row["id"] for row in conn.execute(
        "SELECT id FROM part WHERE mpn = ? ORDER BY id", (scanned.mpn,))] if scanned.mpn else []
    if vendor_part:
        match, part_id = "vendor_part", vendor_part["part_id"]
    else:
        match, part_id = ("mpn", same_mpn[0]) if same_mpn else ("new", None)
        vendor_part = _vendor_part(conn, scanned, part_id)
    duplicates = received_lots(conn, payload)
    return IntakePlan(
        scanned, match, part_id, vendor_part["id"] if vendor_part else None,
        [i for i in same_mpn if i != part_id], guess_lot_type(scanned), scanned.quantity,
        duplicates)


def receive(
    conn: sqlite3.Connection, payload: str, *, quantity: int | None = None,
    lot_type: LotType | None = None, location_id: int | None = None,
    category: str | None = None, allow_duplicate: bool = False,
) -> tuple[IntakePlan, sqlite3.Row, str | None]:
    """Create whatever the plan says is missing, then the lot with its intake movement.
    The third return is the vendor-API enrichment note (None when nothing changed)."""
    with records.atomic(conn):
        intake = plan(conn, payload)
        scanned = intake.scanned
        if intake.duplicate_lot_ids and not allow_duplicate:
            raise DuplicateScan(intake.duplicate_lot_ids)
        if (quantity := quantity if quantity is not None else intake.quantity) is None:
            raise ValueError("The label has no quantity; supply one")
        part_id = intake.part_id
        if part_id is None:
            if not (name := scanned.mpn or scanned.vendor_pn):
                raise ValueError("The label has neither an MPN nor a vendor part number")
            part_id = stock.create_part(conn, name, mpn=scanned.mpn,
                                        manufacturer=scanned.manufacturer, category=category)
        vendor_part_id = intake.vendor_part_id
        if vendor_part_id is None and scanned.vendor != "other" and scanned.vendor_pn:
            vendor_part_id = stock.create_vendor_part(conn, part_id, scanned.vendor,
                                                      scanned.vendor_pn)
        note = None
        if intake.part_id is None or (vendor_part_id is None and scanned.vendor != "other"):
            note = vendor.enrich_part(conn, part_id, vendor_name=scanned.vendor)
            if vendor_part_id is None and scanned.vendor != "other":
                found = _vendor_part(conn, scanned, part_id)  # enrichment may have added it
                vendor_part_id = found["id"] if found else None
        lot_id = stock.receive_lot(
            conn, part_id, quantity, lot_type or intake.lot_type, LotStatus.ACTIVE,
            location_id, vendor_part_id, order_ref=scanned.order_ref, raw_scan=payload,
            note=f"Scanned {scanned.vendor} label")
        return intake, records.get(conn, "part_lot", lot_id), note
