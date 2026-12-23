"""FastAPI service: static map + journey planning API."""
from __future__ import annotations

from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from railwaytimetable.router import JourneyRouter

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "web"

app = FastAPI(title="广州—东莞—深圳 城际 + 地铁整合地图", version="0.2.0")
router = JourneyRouter()
SERVICE_DATE = router.network["meta"]["effective_date"]


class PlanRequest(BaseModel):
    origin: str = Field(description="station id, e.g. rail:广州东 or metro:广州:体育西路")
    destination: str = Field(description="station id")
    departure_time: str = Field(
        default="08:00",
        pattern=r"^([01]\d|2[0-3]):[0-5]\d$",
        description="departure time, or latest arrival time when time_mode=arrive",
    )
    time_mode: Literal["depart", "arrive"] = "depart"
    transfer_mode: Literal["walk", "run"] = "walk"


@app.get("/")
def root() -> RedirectResponse:
    return RedirectResponse("/map.html")


@app.get("/api/health")
def health() -> dict:
    return {
        "status": "ok",
        "service_date": SERVICE_DATE,
        "stations": len(router.stations),
        "intercity_stations": sum(1 for s in router.stations.values() if s["kind"] == "intercity"),
        "bus_intercity_lines": sum(1 for l in router.network["intercity_lines"] if l.get("service_class") == "bus_intercity"),
        "ticket_12306_lines": sum(1 for l in router.network["intercity_lines"] if l.get("service_class") == "ticket_12306"),
        "intercity_trips": len(router.trips),
        "intercity_trips_by_service_class": {
            "bus_intercity": sum(1 for t in router.trips if t.get("service_class") == "bus_intercity"),
            "ticket_12306": sum(1 for t in router.trips if t.get("service_class") == "ticket_12306"),
        },
        "metro_patterns": len(router.metro_patterns),
        "transfer_time_entries": len(router.transfer_times.entries),
        "transfer_time_errors": router.transfer_times.load_errors,
    }


@app.get("/api/stations")
def stations() -> list[dict]:
    return [
        {
            "id": s["id"],
            "name": s["name"],
            "city": s["city"],
            "kind": s["kind"],
            "in_scope": s.get("in_scope", True),
            "service_class": s.get("service_class", ""),
            "service_class_label": s.get("service_class_label", ""),
        }
        for s in sorted(router.network["stations"], key=lambda x: (x["kind"], x["city"], x["name"]))
    ]


@app.post("/api/plan")
def plan(req: PlanRequest) -> dict:
    try:
        if req.time_mode == "arrive":
            journey = router.plan_arrive_by(
                req.origin, req.destination, req.departure_time, transfer_mode=req.transfer_mode
            )
        else:
            journey = router.plan(req.origin, req.destination, req.departure_time, transfer_mode=req.transfer_mode)
    except KeyError:
        raise HTTPException(status_code=404, detail="unknown station id")
    except LookupError:
        raise HTTPException(status_code=404, detail="no journey found for this time and station pair")
    journey["service_date"] = SERVICE_DATE
    return journey


# Must be mounted last, otherwise it would swallow /api routes.
app.mount("/", StaticFiles(directory=str(WEB), html=True), name="web")
