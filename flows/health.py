import logging
import sqlite3
from contextlib import closing

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from core import db

router = APIRouter(tags=["health"])
logger = logging.getLogger(__name__)


@router.get("/health")
def health():
    try:
        with closing(db.connect()) as conn:
            database = db.database_health(conn)
    except sqlite3.DatabaseError:
        logger.exception("Database health check failed")
        return JSONResponse(
            status_code=503,
            content={"status": "unhealthy", "database": {"initialized": False,
                                                       "error": "Database unavailable"}},
        )
    ready = database["initialized"]
    return JSONResponse(
        status_code=200 if ready else 503,
        content={"status": "ok" if ready else "unhealthy", "database": database},
    )
