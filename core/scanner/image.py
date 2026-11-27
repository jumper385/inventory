"""Find DataMatrix and QR codes (vendor labels) and Code 128 (our labels) in an image."""

import cv2
import numpy as np
import zxingcpp

from core.scanner.record import Code

FORMATS = (zxingcpp.BarcodeFormat.DataMatrix, zxingcpp.BarcodeFormat.QRCode,
           zxingcpp.BarcodeFormat.Code128)


def decode(image: bytes | np.ndarray) -> list[Code]:
    """Encoded image bytes (PNG, JPEG, ...) or a BGR/grayscale array -> codes found."""
    if not isinstance(image, np.ndarray):
        image = cv2.imdecode(np.frombuffer(image, np.uint8), cv2.IMREAD_GRAYSCALE) if image else None
        if image is None:
            raise ValueError("Not a readable image")
    # Plain keeps ECIA separators as control characters; the default HRI mode replaces them.
    barcodes = zxingcpp.read_barcodes(image, formats=FORMATS, text_mode=zxingcpp.TextMode.Plain)
    return [Code(str(b.format), b.text, _corners(b.position)) for b in barcodes]


def _corners(position: zxingcpp.Position) -> tuple[tuple[int, int], ...]:
    points = (position.top_left, position.top_right, position.bottom_right, position.bottom_left)
    return tuple((point.x, point.y) for point in points)
