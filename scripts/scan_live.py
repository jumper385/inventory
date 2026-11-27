"""Live scanner and intake bench: camera -> core.scanner -> annotated window, plus receiving.

    python scripts/scan_live.py                          # webcam 0 (or: python -m scripts.scan_live)
    python scripts/scan_live.py 2                        # another camera index
    python scripts/scan_live.py label.jpg                # a photo or video file
    python scripts/scan_live.py rtsp://CAMERA/stream     # a stream URL (RTSP, HTTP MJPEG, ...)

Green box = vendor label parsed into a part, blue = one of our labels (L12, S3, ...),
orange = code found but nothing recognised it. The panel shows what `r` would do.

Keys:
    r      receive the vendor label in view (and shelve it if a shelf label is in view too);
           with a lot label + shelf label in view, move that lot to the shelf. New parts are
           enriched from the vendor APIs (description, vendor part numbers)
    a / R  receive a label that was already received (a second reel with the same label)
    e      enrich the part in view (a part / lot label, or a received vendor label) from the
           vendor APIs: fills missing description / manufacturer, adds missing vendor parts
    p      print the label of what's in view: a lot, shelf or part label, or a vendor label that was
           already received (prints its lot); with nothing in view, the current lot
    space  pause    s  save the raw frame + payloads to captures/    q  quit
New payloads are also printed to the terminal once each, so they can be copied.
Writes go to INVENTORY_DB (inventory.sqlite3) unless --db says otherwise.
"""

import argparse
import os
import sqlite3
import sys
import textwrap
import threading
import time
from collections.abc import Iterator
from contextlib import closing
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # allow `python scripts/scan_live.py`
from core import db, intake, label, records, scanner, stock, vendor  # noqa: E402
from core.db import MovementReason  # noqa: E402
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


def panel_lines(scans: list[scanner.Scan], status: str, bench: Bench) -> Lines:
    lines = [(status, WHITE)] + [(line, WHITE) for line in textwrap.wrap(bench.message, 52)]
    lines.append((f"current lot: {bench.lot_id}   codes in view: {len(scans)}", WHITE))
    for number, found in enumerate(scans, 1):
        part, (name, colour) = found.part, describe(found)
        lines.append((f"[{number}] {found.code.format} -> {name}", colour))
        lines += bench.describe(found)
        if part:
            lines += [(f"  {key:<13}{getattr(part, key)}", WHITE) for key in PART_FIELDS]
        fields = ecia.fields(found.code.payload)
        if fields is None:
            lines.append((f"  raw {found.code.payload!r}", GREY))
        else:
            lines += [(f"    {di:<5}{value}", GREY) for di, value in fields.items()]
    return lines


def compose(frame: np.ndarray, scans: list[scanner.Scan], status: str, bench: Bench) -> np.ndarray:
    view = draw_boxes(frame, scans)
    view = cv2.resize(view, (round(view.shape[1] * VIEW_HEIGHT / view.shape[0]), VIEW_HEIGHT))
    panel = np.full((VIEW_HEIGHT, PANEL_WIDTH, 3), 30, np.uint8)
    lines = panel_lines(scans, status, bench)[:VIEW_HEIGHT // LINE - 1]
    for row, (line, colour) in enumerate(lines, 1):
        text(panel, line[:52], (10, row * LINE), colour, scale=0.5)
    return np.hstack([view, panel])


Lines = list[tuple[str, tuple]]


@dataclass
class Bench:
    """Intake state: the database, and the lot that a shelf scan would put away."""
    conn: sqlite3.Connection
    lot_id: int | None = None
    message: str = "r receive / shelve   a receive again   e enrich   p print label"
    notes: dict[str, Lines] = field(default_factory=dict)   # payload -> panel lines

    def describe(self, found: scanner.Scan) -> Lines:
        if found.code.payload not in self.notes:
            self.notes[found.code.payload] = record_lines(self.conn, found)
        return self.notes[found.code.payload]


def record_lines(conn: sqlite3.Connection, found: scanner.Scan) -> Lines:
    """What the database knows about a code, or what receiving it would do."""
    if found.part:
        try:
            plan = intake.plan(conn, found.code.payload)
        except ValueError as error:
            return [(f"  {error}", ORANGE)]
        target = "new part" if plan.part_id is None else f"part {plan.part_id} by {plan.match}"
        lines = [(f"  r -> {target}: {plan.quantity} x {plan.lot_type}", GREEN)]
        if plan.duplicate_lot_ids:
            lines.append((f"  ALREADY RECEIVED as lot {plan.duplicate_lot_ids} (a = again)", ORANGE))
        if plan.other_part_ids:
            lines.append((f"  same MPN also on part {plan.other_part_ids}", ORANGE))
        return lines
    if found.label is None or found.label.table == "build_session":
        return []
    if found.label.table == "part_lot":
        row = conn.execute(
            "SELECT p.name || ', ' || l.quantity || ' @ ' || coalesce(s.name, 'no location') "
            "FROM part_lot l JOIN part p ON p.id = l.part_id "
            "LEFT JOIN location s ON s.id = l.location_id WHERE l.id = ?",
            (found.label.id,)).fetchone()
    else:
        row = conn.execute(f"SELECT name FROM {found.label.table} WHERE id = ?",
                           (found.label.id,)).fetchone()
    return [(f"  {row[0]}", BLUE)] if row else [("  not in the database", ORANGE)]


def act(bench: Bench, scans: list[scanner.Scan], again: bool = False) -> str:
    """The r key: receive the vendor label in view, and/or shelve the current lot."""
    vendor = [found for found in scans if found.part]
    # Sets: our labels carry their own code twice (Code 128 and DataMatrix).
    lots = sorted({f.label.id for f in scans if f.label and f.label.table == "part_lot"})
    shelves = sorted({f.label.id for f in scans if f.label and f.label.table == "location"})
    if len(vendor) + len(lots) > 1 or len(shelves) > 1:
        return "Several labels in view: show one item, and at most one shelf"
    done = []
    try:
        if vendor:
            _, lot, note = intake.receive(bench.conn, vendor[0].code.payload,
                                          allow_duplicate=again)
            bench.lot_id = lot["id"]
            done.append(f"received lot {lot['id']}: {lot['quantity']} x {lot['lot_type']}")
            if note:
                done.append(f"enriched: {note}")
        elif lots:
            bench.lot_id = lots[0]
        if shelves and bench.lot_id is not None:
            stock.write_lot(bench.conn, bench.lot_id, {"location_id": shelves[0]},
                            stock.LotChange(MovementReason.MOVE, "Shelved at the bench"))
            done.append(f"lot {bench.lot_id} -> shelf {shelves[0]}")
        bench.conn.commit()
    except (intake.DuplicateScan, ValueError, LookupError, sqlite3.Error) as error:
        bench.conn.rollback()
        return f"Not done: {error}" + (". Same reel? Leave it. A second reel? Press a"
                                         if isinstance(error, intake.DuplicateScan) else "")
    finally:
        bench.notes.clear()
    return "; ".join(done) or "Nothing to do: show a vendor label, a lot label or a shelf label"


def enrich_view(bench: Bench, scans: list[scanner.Scan]) -> str:
    """The e key: enrich the part in view from the vendor APIs."""
    part_ids = set()
    for found in scans:
        if found.part:
            try:
                part_id = intake.plan(bench.conn, found.code.payload).part_id
            except ValueError:
                part_id = None
            if part_id is None:
                return "That label's part doesn't exist yet: press r to receive it"
            part_ids.add(part_id)
        elif found.label and found.label.table == "part":
            part_ids.add(found.label.id)
        elif found.label and found.label.table == "part_lot":
            part_ids.add(records.get(bench.conn, "part_lot", found.label.id)["part_id"])
    if len(part_ids) != 1:
        return "Show one part, lot or received vendor label to enrich"
    try:
        note = vendor.enrich_part(bench.conn, part_ids.pop())
        bench.conn.commit()
    except (LookupError, sqlite3.Error) as error:
        bench.conn.rollback()
        return f"Not enriched: {error}"
    bench.notes.clear()
    return f"enriched: {note}" if note else "No exact MPN match on the vendor APIs"


def print_target(bench: Bench, scans: list[scanner.Scan]) -> tuple[str, int] | str:
    """What p prints: one of our labels in view (a lot first, as its label also carries the
    part's code), then a vendor label in view (the newest lot received from it), then the
    current lot. A string is the reason there is nothing to print."""
    in_view = {found.label.table: found.label.id for found in scans if found.label}
    if table := next((t for t in ("part_lot", "location", "part") if t in in_view), None):
        return table, in_view[table]
    vendor = [found.code.payload for found in scans if found.part]
    if len(vendor) > 1:
        return "Several vendor labels in view: show one"
    if vendor:
        lots = intake.received_lots(bench.conn, vendor[0])
        return ("part_lot", lots[-1]) if lots else "That vendor label isn't received yet: press r"
    if bench.lot_id is None:
        return "Nothing to print: show a label, or receive a lot first"
    return "part_lot", bench.lot_id


def print_label(bench: Bench, scans: list[scanner.Scan]) -> str:
    if isinstance(target := print_target(bench, scans), str):
        return target
    table, record_id = target
    try:
        error = label.try_print(bench.conn, table, record_id)
    except LookupError as missing:
        return f"Not printed: {missing}"
    return f"print failed: {error}" if error else f"printed {label.code(table, record_id)}"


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
    parser.add_argument("--db", help=f"database to receive into (default: {db.DB_PATH})")
    args = parser.parse_args()
    cv2.namedWindow(WINDOW, cv2.WINDOW_NORMAL)
    try:  # closing() stops the reader thread, releases the camera and the database on any exit
        with closing(db.connect(args.db)) as conn, closing(frames(args.source)) as source:
            db.init_db(conn)
            conn.commit()
            run(source, args.captures, Bench(conn))
    finally:
        cv2.destroyAllWindows()


def run(source: Iterator[np.ndarray], captures: Path, bench: Bench) -> None:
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
        cv2.imshow(WINDOW, compose(frame, scans, status + ("  PAUSED" if paused else ""), bench))
        key = cv2.waitKey(1) & 0xFF
        if key == ord("q") or cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE) < 1:
            break
        if key == ord(" "):
            paused = not paused
        if key == ord("s"):
            save(captures, frame, scans)
        if key in (ord("r"), ord("a"), ord("R")):
            bench.message = act(bench, scans, again=key != ord("r"))
            print(bench.message)
        elif key == ord("e"):
            bench.message = enrich_view(bench, scans)
            print(bench.message)
        elif key == ord("p"):
            bench.message = print_label(bench, scans)
            print(bench.message)
        elif key not in (255, ord(" "), ord("s")):
            print(f"key {key} ({chr(key)!r}) is not bound")  # to see what the window receives


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
