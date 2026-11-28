"""ECIA labels: ISO/IEC 15434 format 06, `[)>` RS `06` GS field GS field ... RS EOT.

Each field is an ANSI MH10.8.2 data identifier (DI: up to three digits and a letter)
followed by its value, e.g. `1PNE555P` = DI `1P` (manufacturer part number), value `NE555P`.
Vendors share the format and differ in which DIs they fill, so a vendor parser only
needs to recognise its labels and say which DIs hold its part number and order number.
"""

import re

from core.scanner.record import ScannedPart

RS, GS, EOT = "\x1e", "\x1d", "\x04"
# Readers and copy/paste sometimes turn separators into Unicode control pictures.
_PICTURES = str.maketrans({"␞": RS, "␝": GS, "␄": EOT})
_HEADER = re.compile(r"\[\)>\x1e?06\x1d")
_FIELD = re.compile(r"(\d{0,3}[A-Z])(.*)", re.S)


def fields(payload: str) -> dict[str, str] | None:
    """DI -> value for a format 06 payload, or None if the payload isn't one."""
    text = payload.translate(_PICTURES)
    header = _HEADER.search(text)
    if header is None:
        return None
    body = text[header.end():].split(RS)[0]
    found: dict[str, str] = {}
    for chunk in body.split(GS):
        if (match := _FIELD.fullmatch(chunk)) and match[2].strip():
            found.setdefault(match[1], match[2].strip())
    return found


def part(
    found: dict[str, str], vendor: str, raw: str, *,
    vendor_pn: str = "P", order_ref: str = "K",
) -> ScannedPart:
    quantity = found.get("Q", "")
    return ScannedPart(
        vendor=vendor, mpn=found.get("1P"), manufacturer=found.get("1V"),
        vendor_pn=found.get(vendor_pn), order_ref=found.get(order_ref),
        quantity=int(quantity) if quantity.isdigit() else None, raw=raw,
    )


def parse(payload: str) -> ScannedPart | None:
    """Fallback for any ECIA label no vendor parser claimed. A payload without a part
    number (1P or P) — our own location labels, say — is not a part record."""
    found = fields(payload)
    if found is None or not (found.get("1P") or found.get("P")):
        return None
    return part(found, "other", payload)
