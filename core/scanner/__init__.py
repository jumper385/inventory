"""Label photo or scanned text -> one structured part record, regardless of vendor.

To add a vendor, write `core/scanner/<vendor>.py` with `parse(payload) -> ScannedPart | None`
and add it to PARSERS. The first parser that returns a part wins, so keep specific vendors
before the generic ECIA fallback. Use `ecia.fields` / `ecia.part` for ECIA labels.
"""

import numpy as np

from core.label import read_label
from core.scanner import digikey, ecia, lcsc, mouser
from core.scanner.image import decode
from core.scanner.record import Code, Scan, ScannedPart

PARSERS = (digikey.parse, mouser.parse, lcsc.parse, ecia.parse)

__all__ = ["Code", "Scan", "ScannedPart", "decode", "parse", "scan"]


def parse(payload: str) -> ScannedPart | None:
    for parser in PARSERS:
        if (part := parser(payload)) is not None:
            return part
    return None


def scan(image: bytes | np.ndarray) -> list[Scan]:
    return [Scan(code, parse(code.payload), read_label(code.payload)) for code in decode(image)]
