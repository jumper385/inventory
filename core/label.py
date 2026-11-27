"""Label barcodes (Code 128) and label images for the Brother QL-700 (62 mm tape).

A code is a kind prefix and an ID. New labels print in the Part-DB-era form
`L_00000000000012` so every label in the store looks the same; `read_label` also accepts
the short `L12`. Lot labels carry the lot's code and its part's code.
"""

import os
import re
import sqlite3
from dataclasses import dataclass

import numpy as np
import zxingcpp
from PIL import Image, ImageDraw, ImageFont

from core import records

TABLES = {"L": "part_lot", "P": "part", "S": "location", "B": "build_session"}
DIGITS = {"L": 14, "P": 14, "S": 12, "B": 12}
_LABEL = re.compile(r"([LPSB])_?0*([1-9]\d*)")

WIDTH, MARGIN = 696, 6                    # printable dots across 62 mm tape
TITLE_SIZE, DESC_SIZE, CODE_SIZE = 24, 14, 14
TITLE_LINES, DESC_LINES = 3, 5
BAR_HEIGHT, BAR_MAX_MODULE, QUIET = 24, 2, 10


@dataclass(frozen=True)
class Label:
    table: str
    id: int


def read_label(text: str) -> Label | None:
    match = _LABEL.fullmatch(text.strip().upper())
    return Label(TABLES[match[1]], int(match[2])) if match else None


def code(table: str, record_id: int) -> str:
    prefix = next(prefix for prefix, name in TABLES.items() if name == table)
    return f"{prefix}_{record_id:0{DIGITS[prefix]}d}"


def content(conn: sqlite3.Connection, table: str, record_id: int) -> tuple[str, str, list[str]]:
    """(title, description, codes) for a part, lot or location; the record's own code first."""
    row = records.get(conn, table, record_id)
    if table == "location":
        return row["name"], "", [code(table, record_id)]
    part = row if table == "part" else records.get(conn, "part", row["part_id"])
    desc = " · ".join(filter(None, [part["description"], row["order_ref"]
                                    if table == "part_lot" else None]))
    codes = [code(table, record_id)] + ([code("part", part["id"])] if table == "part_lot" else [])
    return part["name"], desc, codes


def _font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.load_default(size=size)


def _wrap(text: str, font: ImageFont.FreeTypeFont, max_lines: int) -> list[str]:
    """Wrap by pixel width; overlong words are cut, and cut-off text ends in '...'."""
    width, lines, line = WIDTH - 2 * MARGIN, [], ""
    for word in text.split():
        while font.getlength(word) > width:
            cut = len(word)
            while cut > 1 and font.getlength(word[:cut]) > width:
                cut -= 1
            lines += [line] if line else []
            lines.append(word[:cut])
            line, word = "", word[cut:]
        if font.getlength(f"{line} {word}".strip()) <= width:
            line = f"{line} {word}".strip()
        else:
            lines.append(line)
            line = word
    lines += [line] if line else []
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1].rstrip(". ") + "..."
    return lines


def _barcode(text: str) -> Image.Image:
    """Code 128 bars at the widest whole-dot module that fits, with quiet zones."""
    symbol = zxingcpp.create_barcode(text, zxingcpp.BarcodeFormat.Code128)
    modules = np.array(zxingcpp.write_barcode_to_image(symbol, add_quiet_zones=False))[0]
    module = max(1, min((WIDTH - 2 * MARGIN) // (len(modules) + 2 * QUIET), BAR_MAX_MODULE))
    row = np.pad(np.repeat(modules, module), QUIET * module, constant_values=255)
    return Image.fromarray(np.tile(row, (BAR_HEIGHT, 1)).astype(np.uint8))


def render(title: str, desc: str, codes: list[str]) -> Image.Image:
    """Title, description, then each code as a barcode with its text underneath."""
    title_font, desc_font, code_font = _font(TITLE_SIZE), _font(DESC_SIZE), _font(CODE_SIZE)
    blocks = [(line, title_font, int(TITLE_SIZE * 1.2)) for line in
              _wrap(title, title_font, TITLE_LINES)]
    blocks += [(line, desc_font, int(DESC_SIZE * 1.25)) for line in
               _wrap(desc, desc_font, DESC_LINES)]
    bars = [_barcode(text) for text in codes]
    gap, code_height = 12, int(CODE_SIZE * 1.2) + 4
    height = (2 * MARGIN + sum(h for *_, h in blocks) + gap
              + sum(bar.height + code_height for bar in bars))
    image = Image.new("L", (WIDTH, height), 255)
    draw, y = ImageDraw.Draw(image), MARGIN
    for line, font, line_height in blocks:
        draw.text((MARGIN, y), line, fill=0, font=font)
        y += line_height
    y += gap
    for text, bar in zip(codes, bars):
        image.paste(bar, ((WIDTH - bar.width) // 2, y))
        draw.text((WIDTH // 2, y + bar.height + 2), text, fill=0, font=code_font, anchor="mt")
        y += bar.height + code_height
    return image


def label_image(conn: sqlite3.Connection, table: str, record_id: int) -> Image.Image:
    return render(*content(conn, table, record_id))


def print_image(image: Image.Image) -> None:
    """Send to the QL-700. Settings match the old printer project's .env."""
    printer = os.environ.get("BROTHER_QL_PRINTER")
    if not printer:
        raise RuntimeError("Set BROTHER_QL_PRINTER in .env (find it: brother_ql -b pyusb discover)")
    from brother_ql.backends.helpers import send
    from brother_ql.conversion import convert
    from brother_ql.raster import BrotherQLRaster

    raster = BrotherQLRaster(os.environ.get("BROTHER_QL_MODEL", "QL-700"))
    instructions = convert(qlr=raster, images=[image.convert("RGB")],
                           label=os.environ.get("BROTHER_QL_LABEL", "62"), rotate="0", cut=True)
    send(instructions, printer, "pyusb", blocking=True)


def try_print(conn: sqlite3.Connection, table: str, record_id: int) -> str | None:
    """Print a record's label; a printer problem comes back as text instead of raising."""
    image = label_image(conn, table, record_id)
    try:
        print_image(image)
    except Exception as error:  # noqa: BLE001 - any printer / USB / driver failure
        return str(error)
    return None
