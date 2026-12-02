"""Label codes and label images for the Brother QL-700 (62 mm tape).

A code is a kind prefix and an ID. New labels print in the Part-DB-era form
`L_00000000000012` so every label in the store looks the same; `read_label` also accepts
the short `L12`. Labels show text and one Code 128 per code on the left (lot labels carry the
lot's code and its part's code), and a square DataMatrix on the right holding an ECIA
(ISO/IEC 15434 format 06) payload: the standard DIs (1P MPN, 1V manufacturer, Q quantity,
K order reference) so any ECIA reader makes sense of the label, plus the custom DI CODE_DI
carrying the label's own code so a scan still resolves back into this system.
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
CODE_DI = "21Z"   # custom ECIA DI carrying the label's own code (11Z-20Z are Digi-Key's)

WIDTH, MARGIN = 696, 6                    # printable dots across 62 mm tape
TITLE_SIZE, DESC_SIZE, CODE_SIZE = 24, 14, 14
TITLE_LINES, DESC_LINES = 3, 5
BAR_HEIGHT, BAR_MAX_MODULE, QUIET = 24, 2, 10
MATRIX_MIN_MODULE, MATRIX_MAX_MODULE = 3, 8   # DataMatrix module size in dots


@dataclass(frozen=True)
class Label:
    table: str
    id: int


def _match(text: str) -> Label | None:
    match = _LABEL.fullmatch(text.strip().upper())
    return Label(TABLES[match[1]], int(match[2])) if match else None


def read_label(text: str) -> Label | None:
    """Our code as plain text, or in the CODE_DI field of an ECIA payload."""
    if (found := _match(text)) is not None:
        return found
    from core.scanner import ecia  # lazy: core.scanner imports this module
    fields = ecia.fields(text)
    return _match(fields[CODE_DI]) if fields and CODE_DI in fields else None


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


def payload(conn: sqlite3.Connection, table: str, record_id: int) -> str:
    """The label's DataMatrix content: an ECIA format 06 payload, so any ECIA reader gets
    the part number, quantity etc.; the custom CODE_DI field carries the label's own code."""
    from core.scanner import ecia  # lazy: core.scanner imports this module
    row = records.get(conn, table, record_id)
    fields: list[tuple[str, str]] = []
    if table != "location":
        part = row if table == "part" else records.get(conn, "part", row["part_id"])
        fields = [("1P", part["mpn"] or part["name"]), ("1V", part["manufacturer"] or "")]
        if table == "part_lot":
            fields += [("Q", str(row["quantity"])), ("K", row["order_ref"] or "")]
    fields.append((CODE_DI, code(table, record_id)))
    body = ecia.GS.join(f"{di}{value}" for di, value in fields if value)
    return f"[)>{ecia.RS}06{ecia.GS}{body}{ecia.RS}{ecia.EOT}"


def _font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.load_default(size=size)


def _wrap(text: str, font: ImageFont.FreeTypeFont, max_lines: int, width: int) -> list[str]:
    """Wrap to a pixel width; overlong words are cut, and cut-off text ends in '...'."""
    lines, line = [], ""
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


def _modules(text: str, symbology: zxingcpp.BarcodeFormat, **options) -> np.ndarray:
    """One array element per module (0 = dark), without quiet zones."""
    symbol = zxingcpp.create_barcode(text, symbology, **options)
    return np.array(zxingcpp.write_barcode_to_image(symbol, add_quiet_zones=False))


def _barcode(text: str, width: int) -> Image.Image:
    """Code 128 bars at the widest whole-dot module that fits the width, with quiet zones."""
    modules = _modules(text, zxingcpp.BarcodeFormat.Code128)[0]
    module = max(1, min(width // (len(modules) + 2 * QUIET), BAR_MAX_MODULE))
    row = np.pad(np.repeat(modules, module), QUIET * module, constant_values=255)
    return Image.fromarray(np.tile(row, (BAR_HEIGHT, 1)).astype(np.uint8))


def _text_and_bars(title: str, desc: str, codes: list[str], width: int) -> Image.Image:
    """Title, description, then each code as a barcode with its text underneath."""
    title_font, desc_font, code_font = _font(TITLE_SIZE), _font(DESC_SIZE), _font(CODE_SIZE)
    blocks = [(line, title_font, int(TITLE_SIZE * 1.2)) for line in
              _wrap(title, title_font, TITLE_LINES, width)]
    blocks += [(line, desc_font, int(DESC_SIZE * 1.25)) for line in
               _wrap(desc, desc_font, DESC_LINES, width)]
    bars = [_barcode(text, width) for text in codes]
    gap, code_height = 12, int(CODE_SIZE * 1.2) + 4
    height = sum(h for *_, h in blocks) + gap + sum(bar.height + code_height for bar in bars)
    image = Image.new("L", (width, height), 255)
    draw, y = ImageDraw.Draw(image), 0
    for line, font, line_height in blocks:
        draw.text((0, y), line, fill=0, font=font)
        y += line_height
    y += gap
    for text, bar in zip(codes, bars):
        image.paste(bar, ((width - bar.width) // 2, y))
        draw.text((width // 2, y + bar.height + 2), text, fill=0, font=code_font, anchor="mt")
        y += bar.height + code_height
    return image


def render(title: str, desc: str, codes: list[str], matrix: str | None = None) -> Image.Image:
    """Text and barcodes on the left; `matrix` (the label's own code by default) as a
    DataMatrix on the right, as large as the left side's height allows, so it rarely
    makes the label taller."""
    modules = _modules(matrix or codes[0], zxingcpp.BarcodeFormat.DataMatrix, force_square=True)
    span = modules.shape[0] + 2                       # the symbol plus a one-module quiet zone
    left = _text_and_bars(title, desc, codes, WIDTH - 2 * MARGIN - span * MATRIX_MAX_MODULE)
    module = max(MATRIX_MIN_MODULE, min((left.height + 2 * MARGIN) // span, MATRIX_MAX_MODULE))
    matrix = Image.fromarray(np.kron(modules, np.ones((module, module))).astype(np.uint8))
    height = max(left.height + 2 * MARGIN, span * module)
    image = Image.new("L", (WIDTH, height), 255)
    image.paste(left, (MARGIN, MARGIN))
    image.paste(matrix, (WIDTH - module - matrix.width, (height - matrix.height) // 2))
    return image


def label_image(conn: sqlite3.Connection, table: str, record_id: int) -> Image.Image:
    return render(*content(conn, table, record_id), payload(conn, table, record_id))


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
    backend = {"usb": "pyusb", "tcp": "network"}.get(printer.split("://", 1)[0], "pyusb")
    send(instructions, printer, backend, blocking=True)


def try_print(conn: sqlite3.Connection, table: str, record_id: int) -> str | None:
    """Print a record's label; a printer problem comes back as text instead of raising."""
    image = label_image(conn, table, record_id)
    try:
        print_image(image)
    except Exception as error:  # noqa: BLE001 - any printer / USB / driver failure
        return str(error)
    return None
