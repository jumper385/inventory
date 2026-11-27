"""Label barcodes (Code 128): a kind prefix and an ID, e.g. `L12` = part_lot 12.

Labels printed for Part-DB read `L_00000000000012` (underscore, zero padded). Both forms resolve
to the same record, so IDs kept by the Part-DB import keep their existing labels valid.
"""

import re
from dataclasses import dataclass

TABLES = {"L": "part_lot", "P": "part", "S": "location", "B": "build_session"}
_LABEL = re.compile(r"([LPSB])_?0*([1-9]\d*)")


@dataclass(frozen=True)
class Label:
    table: str
    id: int


def read_label(text: str) -> Label | None:
    match = _LABEL.fullmatch(text.strip().upper())
    return Label(TABLES[match[1]], int(match[2])) if match else None
