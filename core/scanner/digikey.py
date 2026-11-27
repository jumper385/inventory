"""Digi-Key labels (ECIA format 06).

P Digi-Key PN, or your own customer reference when you set one; 30P Digi-Key PN on newer
labels (preferred when present), 1P MPN, Q quantity, K your PO, 1K Digi-Key sales order, 10K invoice,
9D date code, 1T lot, 4L country of origin, 11Z-13Z / 20Z Digi-Key internal fields.
"""

from core.scanner import ecia
from core.scanner.record import ScannedPart

_INTERNAL = ("11Z", "12Z", "13Z", "20Z")


def parse(payload: str) -> ScannedPart | None:
    found = ecia.fields(payload)
    if found is None:
        return None
    if not (any(di in found for di in _INTERNAL) or found.get("P", "").endswith("-ND")):
        return None
    vendor_pn = "30P" if "30P" in found else "P"
    return ecia.part(found, "digikey", payload, vendor_pn=vendor_pn, order_ref="1K")
