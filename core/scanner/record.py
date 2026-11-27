"""What the scanner returns, regardless of vendor."""

from dataclasses import dataclass

from core.label import Label


@dataclass(frozen=True)
class Code:
    format: str                        # "Data Matrix", "QR Code", "Code 128"
    payload: str                       # decoded text, control characters intact
    box: tuple[tuple[int, int], ...]   # corners: top-left, top-right, bottom-right, bottom-left


@dataclass(frozen=True)
class ScannedPart:
    vendor: str                        # "digikey", "mouser", "lcsc" or "other"
    mpn: str | None
    manufacturer: str | None
    vendor_pn: str | None
    quantity: int | None
    order_ref: str | None
    raw: str


@dataclass(frozen=True)
class Scan:
    code: Code
    part: ScannedPart | None           # None when no parser recognises the payload
    label: Label | None = None         # set when the code is one of our own labels (L12, S3, ...)
