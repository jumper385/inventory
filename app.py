import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, closing

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from core import db, records
from flows import categories, health, intake, labels, locations, scan, stock, vendors


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    with closing(db.connect()) as conn:
        db.init_db(conn)
        conn.commit()
    yield


app = FastAPI(title="Inventory API", lifespan=lifespan)
for router in (health.router, categories.router, locations.router,
               stock.parts, stock.vendors, stock.lots, scan.router, intake.router,
               labels.router, vendors.router):
    app.include_router(router)


@app.exception_handler(records.NotFoundError)
async def missing_record(request: Request, exc: records.NotFoundError) -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": str(exc)})


@app.exception_handler(ValueError)
async def invalid_input(request: Request, exc: ValueError) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": str(exc)})


@app.exception_handler(sqlite3.IntegrityError)
async def conflicting_record(request: Request, exc: sqlite3.IntegrityError) -> JSONResponse:
    return JSONResponse(status_code=409, content={"detail": str(exc)})
