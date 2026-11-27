import io
from typing import Literal

from fastapi import APIRouter, Response
from fastapi.responses import JSONResponse

from core import label
from flows.crud import DB

router = APIRouter(prefix="/labels", tags=["labels"])
Kind = Literal["part", "part_lot", "location"]


@router.get("/{table}/{record_id}.png", response_class=Response)
def preview(table: Kind, record_id: int, conn: DB):
    buffer = io.BytesIO()
    label.label_image(conn, table, record_id).save(buffer, "PNG")
    return Response(buffer.getvalue(), media_type="image/png")


@router.post("/{table}/{record_id}/print")
def print_label(table: Kind, record_id: int, conn: DB):
    if error := label.try_print(conn, table, record_id):
        return JSONResponse(status_code=503, content={"detail": error})
    return {"printed": label.code(table, record_id)}
