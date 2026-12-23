#!/usr/bin/env python3
"""Embed the generated network and build the compact browser timetable."""
from datetime import datetime, timezone
from pathlib import Path
import json

ROOT = Path(__file__).resolve().parents[1]
template = (ROOT / "web" / "map.template.html").read_text(encoding="utf-8")
network = json.loads((ROOT / "data" / "processed" / "network.json").read_text(encoding="utf-8"))
trips = json.loads((ROOT / "data" / "processed" / "intercity_trips.json").read_text(encoding="utf-8"))
payload = json.dumps(network, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
out = template.replace("/*__NETWORK_JSON__*/null", payload)
out = out.replace("__BUILD_VERSION__", datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S"))
(ROOT / "web" / "map.html").write_text(out, encoding="utf-8")
# Keep a copy next to the page so the map + CSV can be served as a self-contained folder.
(ROOT / "web" / "stations.csv").write_bytes((ROOT / "data" / "processed" / "stations.csv").read_bytes())
(ROOT / "web" / "transfer_times.csv").write_bytes((ROOT / "data" / "transfer_times.csv").read_bytes())
hk_calendar = ROOT / "data" / "processed" / "hk_calendar.json"
if hk_calendar.exists():
    (ROOT / "web" / "hk_calendar.json").write_bytes(hk_calendar.read_bytes())
(ROOT / "web" / "intercity_trips.json").unlink(missing_ok=True)
station_ids: list[str] = []
station_index: dict[str, int] = {}
compact_trips = []
for trip in trips:
    stop_rows = []
    previous_arrival = 0
    previous_departure = 0
    for stop in trip["stops"]:
        station_id = stop["station_id"]
        if station_id not in station_index:
            station_index[station_id] = len(station_ids)
            station_ids.append(station_id)
        arrival = stop["arr"]
        departure = stop["dep"]
        stop_rows.append([station_index[station_id], arrival - previous_arrival, departure - previous_departure])
        previous_arrival = arrival
        previous_departure = departure
    compact_trips.append(
        [
            trip["train_code"],
            "b" if trip["service_class"] == "bus_intercity" else "t",
            stop_rows,
            trip.get("line_ids", []),
        ]
    )
compact = {"version": 1, "station_ids": station_ids, "trips": compact_trips}
(ROOT / "web" / "timetable.json").write_text(
    json.dumps(compact, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
)
print(f"wrote web/map.html ({len(out):,} chars)")
