from core import records, stock
from core.db import LotStatus
from flows.crud import DB, Limit, Offset, read_router
from flows.models import (
    LotCreate, LotUpdate, PartCreate, PartUpdate, VendorPartCreate, VendorPartUpdate,
)

parts = read_router("/parts", "part", with_list=False)
vendors = read_router("/vendor-parts", "vendor_part")
lots = read_router("/lots", "part_lot", with_list=False)


@parts.get("")
def list_parts(conn: DB, q: str | None = None, category_id: int | None = None,
               limit: Limit = 100, offset: Offset = 0):
    if q:
        rows = stock.find_parts(conn, q, category_id=category_id, limit=limit, offset=offset)
    elif category_id is not None:
        rows = stock.parts_in_category(conn, category_id, limit=limit, offset=offset)
    else:
        rows = records.list_records(conn, "part", limit=limit, offset=offset)
    return [dict(row) for row in rows]


@lots.get("")
def list_lots(conn: DB, part_id: int | None = None, location_id: int | None = None,
              status: LotStatus | None = None, unlocated: bool = False,
              limit: Limit = 100, offset: Offset = 0):
    if unlocated and location_id is not None:
        raise ValueError("unlocated and location_id exclude each other")
    filters = {key: value for key, value in
               {"part_id": part_id, "location_id": location_id, "status": status}.items()
               if value is not None}
    if unlocated:
        filters["location_id"] = None
    return [dict(row) for row in
            records.list_records(conn, "part_lot", limit=limit, offset=offset, **filters)]


@parts.post("", status_code=201)
def create_part(payload: PartCreate, conn: DB):
    part_id = stock.create_part(conn, **payload.model_dump())
    return dict(records.get(conn, "part", part_id))


@parts.patch("/{record_id}")
def update_part(record_id: int, payload: PartUpdate, conn: DB):
    return dict(stock.update_part(conn, record_id, payload.model_dump(exclude_unset=True)))


@vendors.post("", status_code=201)
def create_vendor_part(payload: VendorPartCreate, conn: DB):
    vendor_id = stock.create_vendor_part(conn, **payload.model_dump())
    return dict(records.get(conn, "vendor_part", vendor_id))


@vendors.patch("/{record_id}")
def update_vendor_part(record_id: int, payload: VendorPartUpdate, conn: DB):
    return dict(stock.update_vendor_part(
        conn, record_id, payload.model_dump(exclude_unset=True),
    ))


@lots.post("", status_code=201)
def receive_lot(payload: LotCreate, conn: DB):
    lot_id = stock.receive_lot(conn, **payload.model_dump())
    return dict(records.get(conn, "part_lot", lot_id))


@lots.patch("/{record_id}")
def update_lot(record_id: int, payload: LotUpdate, conn: DB):
    values = payload.model_dump(exclude_unset=True, exclude={"reason", "note"})
    return dict(stock.write_lot(
        conn, record_id, values, stock.LotChange(payload.reason, payload.note),
    ))


@lots.delete("/{record_id}")
def retire_lot(record_id: int, conn: DB):
    return dict(stock.retire_lot(conn, record_id))


@lots.get("/{record_id}/movements")
def lot_history(record_id: int, conn: DB):
    return [dict(row) for row in stock.lot_history(conn, record_id)]
