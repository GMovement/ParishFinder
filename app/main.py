from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from . import __version__
from .config import STATIC_DIR
from .db import init_db
from .routers import admin, parishes, places, search

init_db()

app = FastAPI(
    title="Parish Finder",
    description="Find Mass, Confession and Eucharistic Adoration times near you.",
    version=__version__,
)

app.include_router(search.router)
app.include_router(places.router)
app.include_router(parishes.router)
app.include_router(admin.router)


@app.get("/healthz", include_in_schema=False)
def healthz():
    return {"status": "ok", "version": __version__}


app.mount("/", StaticFiles(directory=Path(STATIC_DIR), html=True), name="static")
