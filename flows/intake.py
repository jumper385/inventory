from dataclasses import asdict

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from core import intake, label
from core.db import LotType
from core.label import read_label
from flows.crud import DB
from flows.models import ID, Name, Payload, Quantity, Raw

router = APIRouter(prefix="/intake", tags=["intake"])


class IntakeScan(Payload):
    payload: Raw


class IntakeReceive(IntakeScan):
    quantity: Quantity | None = None
    lot_type: LotType | None = None
    location_id: ID | None = None
    location_label: Name | None = None   # a scanned shelf label, e.g. S_000000000007
    category: Name | None = None         # path for a new part, e.g. "Resistors->Thick Film"
    allow_duplicate: bool = False
    print_label: bool = False            # print the new lot's label on the QL-700


def location_id(body: IntakeReceive) -> int | None:
    if body.location_label is None:
        return body.location_id
    shelf = read_label(body.location_label)
    if body.location_id is not None or shelf is None or shelf.table != "location":
        raise ValueError("location_label must be a location label, without location_id")
    return shelf.id


@router.post("/preview")
def preview(body: IntakeScan, conn: DB):
    return asdict(intake.plan(conn, body.payload))


@router.post("", status_code=201)
def receive(body: IntakeReceive, conn: DB):
    try:
        plan, lot, note = intake.receive(
            conn, body.payload, quantity=body.quantity, lot_type=body.lot_type,
            location_id=location_id(body), category=body.category,
            allow_duplicate=body.allow_duplicate)
    except intake.DuplicateScan as error:
        return JSONResponse(status_code=409,
                            content={"detail": str(error), "lot_ids": error.lot_ids})
    return {"plan": asdict(plan), "lot": dict(lot), "enrichment": note,
            # A printer problem is reported; it never undoes the intake.
            "print_error": label.try_print(conn, "part_lot", lot["id"]) if body.print_label else None}
