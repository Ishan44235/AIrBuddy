"""PreFlight Copilot web app.

Run from the project root:
    python -m uvicorn app.main:app --reload
then open http://127.0.0.1:8000
"""
import asyncio
import json

from fastapi import FastAPI, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import advisories, aircraft, airports, briefing
from .config import STATIC, DEFAULT_MINS
from .risk import get as get_scorer

app = FastAPI(title="PreFlight Copilot")
app.mount("/static", StaticFiles(directory=STATIC), name="static")


class Plan(BaseModel):
    dep: str
    arr: str
    etd_utc: str
    tas_kt: float = 105
    cruise_ft: int = 3500
    demo: bool = False
    mins: dict | None = None
    pilot: dict | None = None
    route_mode: str = "vor"          # vor | direct
    via: list[str] | None = None     # optional waypoints (airport or VOR idents)
    aircraft: dict | None = None     # {"model": "C172S", ...edited numbers}


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/health")
def health():
    s = get_scorer()
    return {"ok": True, "model": s.kind, "model_error": s.err}


@app.get("/api/defaults")
def defaults():
    return {"mins": DEFAULT_MINS}


@app.on_event("startup")
async def warm():
    """Load (and on first run download) the airport and VOR tables before the first request."""
    await asyncio.to_thread(airports._tables)
    await asyncio.to_thread(airports.navaids)


@app.get("/api/advisories")
async def get_advisories():
    """Live SIGMETs and G-AIRMETs (next 3 h) for the map."""
    try:
        return await advisories.fetch()
    except Exception as e:
        return {"error": f"{type(e).__name__}"}


@app.get("/api/terrain/test")
async def terrain_test():
    """Open this in the browser to see why terrain fails: tries 2 points near KUNV."""
    from . import terrain
    pts = [(40.849, -77.849), (40.700, -77.900)]
    for p in pts:
        terrain._mem.pop(terrain._key(*p), None)
    vals = await terrain.elevations(pts)
    return {"values_ft": vals, "source": terrain.LAST_SOURCE, "last_error": terrain.LAST_ERROR}


@app.get("/api/aircraft")
def aircraft_list():
    return {"default": aircraft.DEFAULT, "fields": aircraft.FIELDS, "models": aircraft.AIRCRAFT}


@app.get("/api/airports")
def airport_search(q: str = Query("", min_length=0)):
    return airports.search(q)


@app.post("/api/briefing")
async def make_briefing(plan: Plan):
    try:
        return await briefing.build(plan.model_dump())
    except briefing.PlanError as e:
        raise HTTPException(status_code=422, detail=str(e))


@app.post("/api/route/preview")
async def route_preview(plan: Plan):
    try:
        return await briefing.preview(plan.model_dump())
    except briefing.PlanError as e:
        raise HTTPException(422, str(e))


@app.post("/api/briefing/stream")
async def stream_briefing(plan: Plan):
    """Same briefing, streamed as newline-delimited JSON:
    {"type":"step","step":..,"state":"active|done|warn","detail":..}  ... then
    {"type":"result","data":{...}}  or  {"type":"error","detail":..}"""
    q: asyncio.Queue = asyncio.Queue()

    async def progress(step, state, detail="", data=None):
        msg = {"type": "step", "step": step, "state": state, "detail": detail}
        if data is not None:
            msg["data"] = jsonable_encoder(data)        # e.g. route waypoints, stations for the live map
        await q.put(msg)
        await asyncio.sleep(0)                      # let the stream flush

    async def run():
        try:
            data = await briefing.build(plan.model_dump(), progress)
            await q.put({"type": "result", "data": jsonable_encoder(data)})
        except briefing.PlanError as e:
            await q.put({"type": "error", "detail": str(e)})
        except Exception as e:                     # never leave the client hanging
            await q.put({"type": "error", "detail": f"{type(e).__name__}: {e}"})

    async def gen():
        task = asyncio.create_task(run())
        while True:
            msg = await q.get()
            yield json.dumps(msg) + "\n"
            if msg["type"] in ("result", "error"):
                break
        await task

    return StreamingResponse(gen(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
