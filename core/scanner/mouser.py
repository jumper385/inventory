"""Mouser labels (ECIA format 06), often written with a stray leading `>`.

K your PO, 14K PO line, P part number, 1P MPN, Q quantity, 11K Mouser order,
4L country of origin, 1V manufacturer.
"""

from core.scanner import ecia
from core.scanner.record import ScannedPart


def parse(payload: str) -> ScannedPart | None:
    found = ecia.fields(payload)
    if found is None:
        return None
    if not (payload.lstrip().startswith(">[)>") or {"11K", "14K"} <= found.keys()):
        return None
    return ecia.part(found, "mouser", payload, order_ref="11K")
