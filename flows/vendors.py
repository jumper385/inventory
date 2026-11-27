"""Vendor catalogue access: search and enrichment. The API is the centre — the bench
and scripts exercise these endpoints rather than calling core.vendor themselves."""

from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Query

from core import vendor
from flows.crud import DB

router = APIRouter(prefix="/vendors", tags=["vendors"])


@router.get("/search")
def search(q: Annotated[str, Query(min_length=1)], limit: Annotated[int, Query(ge=1, le=100)] = 10):
    """Part details for a keyword / MPN from every configured vendor. Includes each
    vendor's raw product JSON for auditing."""
    return [asdict(offer) for offer in vendor.search(q, limit)]


@router.post("/enrich/{part_id}")
def enrich(part_id: int, conn: DB, dry_run: bool = False):
    """Fill the part's gaps from the vendor APIs. With dry_run the note is computed but
    rolled back."""
    note = vendor.enrich_part(conn, part_id)
    if dry_run:
        conn.rollback()  # get_db would otherwise commit on success
    return {"note": note}
