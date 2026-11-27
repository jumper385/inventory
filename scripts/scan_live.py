"""Live scanner debug view: camera -> core.scanner (decode + parse) -> annotated window.

    python scripts/scan_live.py                          # webcam 0 (or: python -m scripts.scan_live)
    python scripts/scan_live.py 2                        # another camera index
    python scripts/scan_live.py label.jpg                # a photo or video file
    python scripts/scan_live.py rtsp://CAMERA/stream     # a stream URL (RTSP, HTTP MJPEG, ...)

Green box = vendor label parsed into a part, blue = one of our labels (L12, S3, ...),
orange = code found but nothing recognised it.
Keys: q quit, space pause, s save the raw frame + payloads to captures/ (test fixture material).
New payloads are also printed to the terminal once each, so they can be copied.
"""

import argparse
import os
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import closing
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # allow `python scripts/scan_live.py`
from core import scanner  # noqa: E402
from core.scanner import ecia  # noqa: E402

WINDOW = "scanner"
GREEN, BLUE, ORANGE = (0, 200, 0), (255, 160, 40), (0, 140, 255)
WHITE, GREY = (255, 255, 255), (160, 160, 160)
FONT = cv2.FONT_HERSHEY_SIMPLEX
VIEW_HEIGHT, PANEL_WIDTH, LINE = 720, 560, 22
PART_FIELDS = ("mpn", "manufacturer", "vendor_pn", "quantity", "order_ref")
# FFmpeg buffers network streams for smoothness; ask it not to. Override by setting the variable
# yourself, e.g. "rtsp_transport;udp|fflags;nobuffer|flags;low_delay" on a clean wired network.
LOW_LATENCY = "rtsp_transport;tcp|fflags;nobuffer|flags;low_delay|max_delay;0"


def frames(source: str) -> Iterator[np.ndarray]:
    live = source.isdigit() or "://" in source
    still = None if live else cv2.imread(source)
    if still is not None:
        while True:
            yield still
    os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", LOW_LATENCY)
    # Only fatal FFmpeg messages: some cameras pad every MJPEG frame and FFmpeg logs
    # "overread" for each one. Failing to connect is still reported below.
    os.environ.setdefault("OPENCV_FFMPEG_LOGLEVEL", "8")
    capture = cv2.VideoCapture(int(source) if source.isdigit() else source)
    if not capture.isOpened():
        raise SystemExit(f"Cannot open {source}")
    # Ask for a high resolution; small DataMatrix codes need the pixels. Cameras pick the closest.
    capture.set(cv2.CAP_PROP_FRAME_WIDTH, 1920)
    capture.set(cv2.CAP_PROP_FRAME_HEIGHT, 1080)
    try:
        if live:
            yield from newest(capture)
        else:
            while (frame := capture.read())[0]:
                yield frame[1]
    finally:
        capture.release()


def newest(capture: cv2.VideoCapture) -> Iterator[np.ndarray]:
    """Read a live source on a thread and yield only its newest frame.

    Decoding is slower than most cameras, and reading frames one by one would let OpenCV's
    buffer fall further and further behind (seconds of lag on RTSP streams).
    """
    latest: list[np.ndarray | None] = [None]
    fresh, stop = threading.Event(), threading.Event()

    def grab() -> None:
        while not stop.is_set() and (frame := capture.read())[0]:
            latest[0] = frame[1]
            fresh.set()
        stop.set()
        fresh.set()

    reader = threading.Thread(target=grab, daemon=True)
    reader.start()
    try:
        while not stop.is_set():
            fresh.wait(0.5)  # time out so the window stays responsive if the stream stalls
            fresh.clear()
            if latest[0] is not None:
                yield latest[0]
    finally:
        stop.set()
        reader.join(timeout=2)


def text(image: np.ndarray, line: str, origin: tuple[int, int], colour=WHITE, scale=0.55,
         backed: bool = False) -> None:
    thickness = max(1, round(scale * 1.5))
    if backed:  # dark box so the label stays readable on any background
        (width, height), base = cv2.getTextSize(line, FONT, scale, thickness)
        x, y = origin
        cv2.rectangle(image, (x - 4, y - height - 6), (x + width + 4, y + base + 2), (30, 30, 30), -1)
    cv2.putText(image, line, origin, FONT, scale, colour, thickness, cv2.LINE_AA)


def describe(found: scanner.Scan) -> tuple[str, tuple]:
    if found.part:
        return f"{found.part.vendor} {found.part.mpn or '?'}", GREEN
    if found.label:
        return f"{found.label.table} {found.label.id}", BLUE
    return "not recognised", ORANGE


def draw_boxes(frame: np.ndarray, scans: list[scanner.Scan]) -> np.ndarray:
    frame = frame.copy()
    thickness = max(2, frame.shape[0] // 300)
    for number, found in enumerate(scans, 1):
        name, colour = describe(found)
        corners = np.array(found.code.box, np.int32)
        cv2.polylines(frame, [corners], True, colour, thickness)
        x, y = corners.min(axis=0)
        text(frame, f"{number}: {name}", (int(x), max(int(y) - 12, 30)), colour,
             scale=frame.shape[0] / 900, backed=True)
    return frame


def panel_lines(scans: list[scanner.Scan], status: str) -> list[tuple[str, tuple]]:
    lines = [(status, WHITE), (f"codes in view: {len(scans)}", WHITE)]
    for number, found in enumerate(scans, 1):
        part, (name, colour) = found.part, describe(found)
        lines.append((f"[{number}] {found.code.format} -> {name}", colour))
        if part:
            lines += [(f"  {key:<13}{getattr(part, key)}", WHITE) for key in PART_FIELDS]
        fields = ecia.fields(found.code.payload)
        if fields is None:
            lines.append((f"  raw {found.code.payload!r}", GREY))
        else:
            lines += [(f"    {di:<5}{value}", GREY) for di, value in fields.items()]
    return lines


def compose(frame: np.ndarray, scans: list[scanner.Scan], status: str) -> np.ndarray:
    view = draw_boxes(frame, scans)
    view = cv2.resize(view, (round(view.shape[1] * VIEW_HEIGHT / view.shape[0]), VIEW_HEIGHT))
    panel = np.full((VIEW_HEIGHT, PANEL_WIDTH, 3), 30, np.uint8)
    for row, (line, colour) in enumerate(panel_lines(scans, status)[:VIEW_HEIGHT // LINE - 1], 1):
        text(panel, line[:52], (10, row * LINE), colour, scale=0.5)
    return np.hstack([view, panel])


def report_new(scans: list[scanner.Scan], seen: set[str]) -> None:
    for found in scans:
        if found.code.payload not in seen:
            seen.add(found.code.payload)
            part = found.part and {k: v for k, v in asdict(found.part).items() if k != "raw"}
            print(f"{found.code.format}: {found.code.payload!r}\n  -> {part}\n")


def save(folder: Path, frame: np.ndarray, scans: list[scanner.Scan]) -> None:
    folder.mkdir(exist_ok=True)
    stem = folder / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    cv2.imwrite(f"{stem}.png", frame)
    Path(f"{stem}.txt").write_text(
        "".join(f"{found.code.payload!r}\n{found.part}\n\n" for found in scans))
    print(f"saved {stem}.png / .txt")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("source", nargs="?", default="0", help="camera index, image, video or URL")
    parser.add_argument("--captures", type=Path, default=Path("captures"))
    args = parser.parse_args()
    cv2.namedWindow(WINDOW, cv2.WINDOW_NORMAL)
    try:  # closing() stops the reader thread and releases the camera on any exit
        with closing(frames(args.source)) as source:
            run(source, args.captures)
    finally:
        cv2.destroyAllWindows()


def run(source: Iterator[np.ndarray], captures: Path) -> None:
    frame, scans, paused, fps, last, seen = None, [], False, 0.0, time.perf_counter(), set()
    while True:
        if not paused or frame is None:
            if (frame := next(source, None)) is None:
                break
            start = time.perf_counter()
            scans = scanner.scan(frame)
            decode_ms = (time.perf_counter() - start) * 1000
            report_new(scans, seen)
        now = time.perf_counter()
        fps, last = 0.9 * fps + 0.1 / max(now - last, 1e-6), now
        status = f"{fps:4.1f} fps  decode {decode_ms:3.0f} ms  {frame.shape[1]}x{frame.shape[0]}"
        cv2.imshow(WINDOW, compose(frame, scans, status + ("  PAUSED" if paused else "")))
        key = cv2.waitKey(1) & 0xFF
        if key == ord("q") or cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE) < 1:
            break
        if key == ord(" "):
            paused = not paused
        if key == ord("s"):
            save(captures, frame, scans)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
