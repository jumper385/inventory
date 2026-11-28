import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, closing
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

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

# The throwaway test SPA, served last so the API routes and /docs win. SvelteKit later.
app.mount("/", StaticFiles(directory=Path(__file__).parent / "frontend", html=True))


@app.middleware("http")
async def frontend_no_cache(request: Request, call_next):
    """The scaffold is edited often; without this, tabs keep running stale JS."""
    response = await call_next(request)
    if request.url.path in ("/", "/index.html", "/app.js", "/style.css"):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.exception_handler(records.NotFoundError)
async def missing_record(request: Request, exc: records.NotFoundError) -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": str(exc)})


@app.exception_handler(ValueError)
async def invalid_input(request: Request, exc: ValueError) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": str(exc)})


@app.exception_handler(sqlite3.IntegrityError)
async def conflicting_record(request: Request, exc: sqlite3.IntegrityError) -> JSONResponse:
    return JSONResponse(status_code=409, content={"detail": str(exc)})
