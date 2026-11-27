"""LCSC labels: a QR code like `{pbn:PICK...,on:SO...,pc:C77827,pm:<MPN>,qty:30,...}`.

pbn pick batch, on LCSC order number, pc LCSC part number, pm MPN, qty quantity.
"""

from core.scanner.record import ScannedPart


def parse(payload: str) -> ScannedPart | None:
    text = payload.strip()
    if not (text.startswith("{") and text.endswith("}") and "pc:" in text):
        return None
    found = dict(item.split(":", 1) for item in text[1:-1].split(",") if ":" in item)
    quantity = found.get("qty", "")
    return ScannedPart(
        vendor="lcsc", mpn=found.get("pm") or None, manufacturer=None,
        vendor_pn=found.get("pc") or None, order_ref=found.get("on") or None,
        quantity=int(quantity) if quantity.isdigit() else None, raw=payload,
    )
