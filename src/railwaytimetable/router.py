"""Timetable-aware transfer router with line-pair transfer times.

Model
-----
* Intercity C/S services and G/T/D Hong Kong West Kowloon through services use
  the actual 12306 stop times for the effective service day.
* Cross-border G/T/D transfers use a 30-minute default; boarding at Hong Kong
  West Kowloon adds a 45-minute border/security buffer.
* Metro services use a frequency model: line-level first/last departures,
  weekday peak/off-peak headways, station-to-station running times from
  MetroEditor distances or straight-line fallbacks, and a small dwell time.
* The search graph is line-aware:
    R:<station>:<line>  ready to board a specific line
    S:<station>:<line>  just arrived on a specific line
  A ride edge goes R -> S directly to every downstream stop (so staying on a
  train is free).  S -> R is a transfer to another line at the same station;
  S -> R can also walk to a linked station (rail <-> metro).  Transfer times
  are looked up by station pair and line direction from the community-editable
  ``data/transfer_times.csv``; missing entries fall back to type defaults.
  Both a walking and a running time are supported.
"""
from __future__ import annotations

import heapq
import json
import math
from bisect import bisect_left
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from railwaytimetable.transfer_times import TransferTimes

ROOT = Path(__file__).resolve().parents[2]
PROCESSED = ROOT / "data" / "processed"

DWELL_MIN = 0.4
NIGHT = 24 * 60

# Through trains can run over a short connecting segment that is not itself a
# named corridor (e.g. the 赣深—广深 connector).  These synthetic line ids are
# used only for transfer lookup and display.
SYNTHETIC_LINES = {
    "ic:connector_bus": {
        "name": "广州城际（连接段）",
        "service_class": "bus_intercity",
        "color": "#6a994e",
        "is_metro": False,
    },
    "ic:connector_ticket": {
        "name": "国铁城际（连接段）",
        "service_class": "ticket_12306",
        "color": "#b91c1c",
        "is_metro": False,
    },
}


def parse_hhmm(value: str) -> int:
    hh, mm = value.split(":")
    return int(hh) * 60 + int(mm)


def format_minutes(value: int | float) -> str:
    value = int(round(value))
    day, minute = divmod(value, NIGHT)
    text = f"{minute // 60:02d}:{minute % 60:02d}"
    return f"{text} (+{day}天)" if day else text


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _is_peak(t: int) -> bool:
    minute = t % NIGHT
    return (7 * 60 <= minute < 9 * 60) or (17 * 60 <= minute < 19 * 60)


def _trip_starts(service_start: str, service_end: str, peak: float, offpeak: float) -> list[int]:
    t = parse_hhmm(service_start)
    end = parse_hhmm(service_end)
    if end <= t:
        # Services that run past midnight (e.g. MTR 05:30–01:00).
        end += NIGHT
    starts: list[int] = []
    while t <= end:
        starts.append(t)
        t += peak if _is_peak(t) else offpeak
    return starts


@dataclass
class MetroPattern:
    line_id: str
    line_name: str
    color: str
    pattern_id: str
    direction: str
    stops: list[str]
    loop: bool
    avg_speed: float
    service_start: str
    service_end: str
    peak_headway: float
    offpeak_headway: float
    arr_offsets: list[float]
    dep_offsets: list[float]
    cycle_arrival: float | None
    trip_starts: list[int]

    @classmethod
    def build(
        cls,
        *,
        line: dict,
        pattern_id: str,
        direction: str,
        stops: list[str],
        distances: list[float | None],
        loop: bool,
        stations: dict[str, dict],
    ) -> "MetroPattern":
        edge_times = []
        for i, dist in enumerate(distances):
            a = stations[stops[i]]
            b = stations[stops[(i + 1) % len(stops)]]
            if dist is None:
                dist = haversine_km(a["lat_wgs84"], a["lon_wgs84"], b["lat_wgs84"], b["lon_wgs84"]) * 1.15
            edge_times.append(max(1.0, float(dist) / float(line.get("avg_speed_kmh", 36)) * 60.0 + DWELL_MIN))

        n = len(stops)
        arr = [0.0] * n
        dep = [0.0] * n
        cycle_arrival: float | None = None
        if loop:
            dep[0] = 0.0
            arr[0] = 0.0
            for i in range(1, n):
                arr[i] = dep[i - 1] + edge_times[i - 1]
                dep[i] = arr[i] + DWELL_MIN
            cycle_arrival = dep[n - 1] + edge_times[n - 1]
        else:
            dep[0] = 0.0
            arr[0] = 0.0
            for i in range(1, n):
                arr[i] = dep[i - 1] + edge_times[i - 1]
                dep[i] = arr[i] + DWELL_MIN if i < n - 1 else arr[i]

        return cls(
            line_id=line["id"],
            line_name=line["name"],
            color=line.get("color", "#64748b"),
            pattern_id=pattern_id,
            direction=direction,
            stops=stops,
            loop=loop,
            avg_speed=float(line.get("avg_speed_kmh", 36)),
            service_start=line.get("service_start", "06:00"),
            service_end=line.get("service_end", "23:00"),
            peak_headway=float(line.get("headway_peak_min", 6)),
            offpeak_headway=float(line.get("headway_offpeak_min", 8)),
            arr_offsets=arr,
            dep_offsets=dep,
            cycle_arrival=cycle_arrival,
            trip_starts=_trip_starts(
                line.get("service_start", "06:00"),
                line.get("service_end", "23:00"),
                float(line.get("headway_peak_min", 6)),
                float(line.get("headway_offpeak_min", 8)),
            ),
        )

    def next_departure(self, index: int, ready: float) -> tuple[int, float] | None:
        """Return (trip_start_at_first_stop, departure_at_index)."""
        offset = self.dep_offsets[index]
        i = bisect_left(self.trip_starts, ready - offset)
        if i >= len(self.trip_starts):
            return None
        trip_start = self.trip_starts[i]
        return trip_start, trip_start + offset

    def downstream(self, index: int, trip_start: int):
        """Yield (stop_index, arrival_time) for all stops reachable after index."""
        n = len(self.stops)
        if not self.loop:
            for j in range(index + 1, n):
                yield j, trip_start + self.arr_offsets[j]
            return
        for j in range(index + 1, n):
            yield j, trip_start + self.arr_offsets[j]
        # Continue through the first stop and around to earlier stops.
        if self.cycle_arrival is not None:
            for j in range(0, index):
                yield j, trip_start + self.cycle_arrival + self.arr_offsets[j]


class JourneyRouter:
    def __init__(
        self,
        network: dict | None = None,
        trips: list[dict] | None = None,
        transfer_times_path: Path | None = None,
    ):
        if network is None:
            network = json.loads((PROCESSED / "network.json").read_text(encoding="utf-8"))
        if trips is None:
            trips = json.loads((PROCESSED / "intercity_trips.json").read_text(encoding="utf-8"))
        self.network = network
        self.stations = {s["id"]: s for s in network["stations"]}
        self.rail_stations = {s["id"] for s in network["stations"] if s["kind"] == "intercity"}
        self.metro_stations = {s["id"] for s in network["stations"] if s["kind"] == "metro"}
        self.intercity_lines = {line["id"]: line for line in network["intercity_lines"]}
        self.metro_lines = {line["id"]: line for line in network["metro_lines"]}
        self.transfer_times = TransferTimes(transfer_times_path)

        # Metadata for every line, including synthetic connector segments.
        self.line_meta: dict[str, dict] = {}
        for line in network["metro_lines"]:
            self.line_meta[line["id"]] = {
                "name": line["name"],
                "service_class": "metro",
                "color": line.get("color", "#64748b"),
                "is_metro": True,
            }
        for line in network["intercity_lines"]:
            self.line_meta[line["id"]] = {
                "name": line["name"],
                "service_class": line.get("service_class", "ticket_12306"),
                "color": line.get("color", "#b91c1c"),
                "is_metro": False,
                "hk_g": bool(line.get("hk_g")),
            }
        self.line_meta.update(SYNTHETIC_LINES)
        self.hk_west_kowloon = "rail:香港西九龙"

        # Rail <-> metro links, carrying the transfer type (in_station /
        # out_of_station).  The actual minutes come from transfer_times.csv or
        # the type defaults, not from the old single "minutes" field.
        self.links: dict[str, list[tuple[str, str]]] = {}
        for tr in network.get("transfers", []):
            a, b = tr["from"], tr["to"]
            ttype = tr.get("transfer_type") or "in_station"
            self.links.setdefault(a, []).append((b, ttype))
            self.links.setdefault(b, []).append((a, ttype))

        self.lines_at_station: dict[str, set[str]] = {}
        self.metro_patterns: list[MetroPattern] = []
        self.metro_at: dict[tuple[str, str], list[tuple[MetroPattern, int]]] = {}
        self.rail_refs: dict[tuple[str, str], list[tuple[int, int, int]]] = {}
        self.trip_segment_lines: dict[str, list[str]] = {}
        self._build_metro_patterns()
        self._build_intercity_services(trips)

    def _add_line_at(self, station_id: str, line_id: str) -> None:
        self.lines_at_station.setdefault(station_id, set()).add(line_id)

    def _build_metro_patterns(self) -> None:
        for line in self.network["metro_lines"]:
            for p in line["patterns"]:
                stops = p["stop_ids"]
                names = p["station_names"]
                dists = p.get("distances_km") or [None] * (len(stops) - (1 if p.get("loop") else 0))
                loop = bool(p.get("loop"))
                main = MetroPattern.build(
                    line=line,
                    pattern_id=p["id"],
                    direction=p["direction"],
                    stops=stops,
                    distances=dists,
                    loop=loop,
                    stations=self.stations,
                )
                self.metro_patterns.append(main)
                for idx, sid in enumerate(main.stops):
                    self._add_line_at(sid, line["id"])
                    self.metro_at.setdefault((sid, line["id"]), []).append((main, idx))
                if not loop:
                    rev_id = f"{p['id']}_rev"
                    rev_dists = list(reversed(dists))
                    rev_pattern = MetroPattern.build(
                        line=line,
                        pattern_id=rev_id,
                        direction=f"{names[-1]} → {names[0]}",
                        stops=list(reversed(stops)),
                        distances=rev_dists,
                        loop=False,
                        stations=self.stations,
                    )
                    self.metro_patterns.append(rev_pattern)
                    for idx, sid in enumerate(rev_pattern.stops):
                        self._add_line_at(sid, line["id"])
                        self.metro_at.setdefault((sid, line["id"]), []).append((rev_pattern, idx))

    def _segment_line_map(self) -> dict[tuple[str, str], str]:
        """Ordered pair -> corridor id, for choosing an intercity line label."""
        mapping: dict[tuple[str, str], str] = {}
        for line in self.network["intercity_lines"]:
            station_names = line["stations"]
            for i, a in enumerate(station_names):
                for b in station_names[i + 1 :]:
                    mapping.setdefault((a, b), line["id"])
                    mapping.setdefault((b, a), line["id"])
        return mapping

    def _build_intercity_services(self, trips: list[dict]) -> None:
        self.trips = trips
        self.trip_by_code = {t["train_code"]: t for t in trips}
        segment_line_map = self._segment_line_map()
        for ti, trip in enumerate(trips):
            stops = trip["stops"]
            fallback = "ic:connector_bus" if trip.get("service_class") == "bus_intercity" else "ic:connector_ticket"
            declared = [lid for lid in (trip.get("line_ids") or []) if lid in self.intercity_lines]
            seg_lines: list[str] = []
            for a, b in zip(stops, stops[1:]):
                line_id = None
                # Prefer the line(s) the builder actually assigned to this trip.
                # This keeps through G/T/D Hong Kong services on their virtual
                # through-line instead of falling back to an earlier C/S corridor.
                for lid in declared:
                    names = self.intercity_lines[lid].get("stations") or []
                    if a["station_name"] in names and b["station_name"] in names:
                        line_id = lid
                        break
                seg_lines.append(line_id or segment_line_map.get((a["station_name"], b["station_name"]), fallback))
            self.trip_segment_lines[trip["train_code"]] = seg_lines
            for i, lid in enumerate(seg_lines):
                a = stops[i]["station_id"]
                b = stops[i + 1]["station_id"]
                self._add_line_at(a, lid)
                self._add_line_at(b, lid)
                dep = stops[i].get("dep")
                if dep is not None:
                    self.rail_refs.setdefault((a, lid), []).append((int(dep), ti, i))
        for refs in self.rail_refs.values():
            refs.sort(key=lambda x: x[0])

    def _line_categories(self, line_id: str) -> list[str]:
        meta = self.line_meta.get(line_id, {"service_class": "ticket_12306", "is_metro": False})
        if meta.get("is_metro"):
            return ["地铁"]
        if meta.get("service_class") == "bus_intercity":
            return ["广州城际", "公交化城际", "城际"]
        return ["国铁", "仅12306", "城际"]

    def _line_name(self, line_id: str | None) -> str:
        if not line_id:
            return ""
        return self.line_meta.get(line_id, {}).get("name", "")

    def _hk_transfer_type(
        self,
        from_sid: str,
        to_sid: str,
        from_lid: str,
        to_lid: str,
    ) -> str:
        """30-minute transfer involving a HK G/T/D service; 45 minutes when boarding it at West Kowloon."""
        to_hk_g = bool(self.line_meta.get(to_lid, {}).get("hk_g"))
        from_hk_g = bool(self.line_meta.get(from_lid, {}).get("hk_g"))
        # Boarding a G/T/D train at West Kowloon is handled by the 45-minute
        # ride-edge buffer, not as a transfer penalty.  So MTR -> HSR and
        # HSR -> HSR transfers at West Kowloon keep their normal walk/transfer
        # time; the buffer is added only when the train is boarded.
        if to_sid == self.hk_west_kowloon and to_hk_g:
            return "in_station"
        if from_sid == self.hk_west_kowloon and from_hk_g and to_hk_g:
            return "in_station"
        if from_sid == self.hk_west_kowloon and from_hk_g and not to_hk_g:
            # Leaving a cross-border train for the MTR: 30-minute transfer.
            return "hk_transfer"
        if from_hk_g or to_hk_g:
            return "hk_transfer"
        return "in_station"

    def _transfer_time(
        self,
        from_sid: str,
        to_sid: str,
        from_lid: str,
        to_lid: str,
        transfer_type: str,
        mode: str,
    ) -> tuple[float, str, str]:
        from_meta = self.line_meta[from_lid]
        to_meta = self.line_meta[to_lid]
        return self.transfer_times.lookup(
            self.stations[from_sid]["name"],
            self.stations[to_sid]["name"],
            from_meta["name"],
            to_meta["name"],
            self._line_categories(from_lid),
            self._line_categories(to_lid),
            transfer_type,
            mode,
        )

    def _initial_walk_time(
        self,
        origin_sid: str,
        other_sid: str,
        to_lid: str,
        transfer_type: str,
        mode: str,
    ) -> tuple[float, str, str]:
        from_name = "地铁" if origin_sid in self.metro_stations else "城际"
        to_meta = self.line_meta[to_lid]
        return self.transfer_times.lookup(
            self.stations[origin_sid]["name"],
            self.stations[other_sid]["name"],
            from_name,
            to_meta["name"],
            [from_name],
            self._line_categories(to_lid),
            transfer_type,
            mode,
        )

    def _station_brief(self, sid: str) -> dict:
        s = self.stations[sid]
        return {"id": sid, "name": s["name"], "city": s["city"], "kind": s["kind"]}

    def _empty_journey(self, origin: str, destination: str, departure_time: str, mode: str) -> dict:
        return {
            "origin": self._station_brief(origin),
            "destination": self._station_brief(destination),
            "departure_time": departure_time,
            "arrival_time": departure_time,
            "duration_min": 0.0,
            "transfers": 0,
            "transfer_mode": mode,
            "legs": [],
        }

    def plan(
        self,
        origin: str,
        destination: str,
        departure_time: str,
        weekday: bool = True,
        transfer_mode: str = "walk",
    ) -> dict:
        if origin not in self.stations or destination not in self.stations:
            raise KeyError("unknown station")
        if transfer_mode not in {"walk", "run"}:
            raise ValueError("transfer_mode must be 'walk' or 'run'")
        if origin == destination:
            return self._empty_journey(origin, destination, departure_time, transfer_mode)

        mode = transfer_mode
        start_min = parse_hhmm(departure_time)
        # Virtual start node so an initial walk to a linked station can also be
        # reconstructed as a real leg.
        start_node = ("O", origin, "")
        dist: dict[tuple[str, str, str], float] = {start_node: float(start_min)}
        prev: dict[tuple[str, str, str], tuple[tuple[str, str, str], dict]] = {}
        pq: list[tuple[float, tuple[str, str, str]]] = []

        def relax(node: tuple[str, str, str], time: float, parent: tuple[str, str, str], action: dict) -> None:
            old = dist.get(node)
            if old is None or time < old - 1e-9:
                dist[node] = time
                prev[node] = (parent, action)
                heapq.heappush(pq, (time, node))

        # Initial boarding states at the origin.  The 45-minute West Kowloon
        # buffer is applied when actually boarding a G/T/D train (ride edge),
        # so walking to/from the station itself is not penalised.
        for lid in sorted(self.lines_at_station.get(origin, set())):
            relax(("R", origin, lid), float(start_min), start_node, {"type": "start"})

        # The user may walk from the origin to an adjacent linked station
        # before boarding the first vehicle.
        for other, ttype in self.links.get(origin, []):
            for to_lid in sorted(self.lines_at_station.get(other, set())):
                minutes, source, note = self._initial_walk_time(origin, other, to_lid, ttype, mode)
                relax(
                    ("R", other, to_lid),
                    float(start_min) + minutes,
                    start_node,
                    {
                        "type": "walk",
                        "from": origin,
                        "to": other,
                        "minutes": minutes,
                        "from_line": None,
                        "to_line": to_lid,
                        "transfer_type": ttype,
                        "source": source,
                        "note": note,
                    },
                )

        while pq:
            time, node = heapq.heappop(pq)
            if time > dist.get(node, float("inf")) + 1e-9:
                continue
            kind, sid, lid = node

            if kind == "R":
                meta = self.line_meta[lid]
                if meta.get("is_metro"):
                    for pattern, idx in self.metro_at.get((sid, lid), []):
                        nxt = pattern.next_departure(idx, time)
                        if nxt is None:
                            continue
                        _, dep_time = nxt
                        if dep_time < time - 1e-9:
                            continue
                        for j, arrival in pattern.downstream(idx, nxt[0]):
                            st_id = pattern.stops[j]
                            action = {
                                "type": "ride",
                                "mode": "metro",
                                "line_id": pattern.line_id,
                                "line_name": pattern.line_name,
                                "service_class": "metro",
                                "color": pattern.color,
                                "trip_code": pattern.pattern_id,
                                "from": sid,
                                "to": st_id,
                                "depart": dep_time,
                                "arrive": arrival,
                                "board_ready": time,
                                "stops": [self.stations[x]["name"] for x in pattern.stops[idx : j + 1]]
                                if j >= idx
                                else [self.stations[x]["name"] for x in pattern.stops[idx :] + pattern.stops[: j + 1]],
                                "stop_ids": pattern.stops[idx : j + 1]
                                if j >= idx
                                else pattern.stops[idx :] + pattern.stops[: j + 1],
                            }
                            relax(("S", st_id, pattern.line_id), float(arrival), node, action)
                else:
                    ready = time + (45.0 if sid == self.hk_west_kowloon and meta.get("hk_g") else 0.0)
                    for dep, ti, idx in self.rail_refs.get((sid, lid), []):
                        if dep < ready - 1e-9:
                            continue
                        trip = self.trips[ti]
                        stops = trip["stops"]
                        seg_lines = self.trip_segment_lines[trip["train_code"]]
                        for j in range(idx + 1, len(stops)):
                            st = stops[j]
                            arrival = st["arr"]
                            arrival_line = seg_lines[j - 1]
                            action = {
                                "type": "ride",
                                "mode": "intercity",
                                "line_id": lid,
                                "line_name": meta["name"],
                                "service_class": meta["service_class"],
                                "color": meta["color"],
                                "trip_code": trip["train_code"],
                                "from": sid,
                                "to": st["station_id"],
                                "depart": dep,
                                "arrive": arrival,
                                "board_ready": time,
                                "stops": [x["station_name"] for x in stops[idx : j + 1]],
                                "stop_ids": [x["station_id"] for x in stops[idx : j + 1]],
                            }
                            relax(("S", st["station_id"], arrival_line), float(arrival), node, action)
            else:
                # Change to another line at the same physical station.
                for to_lid in sorted(self.lines_at_station.get(sid, set())):
                    transfer_type = self._hk_transfer_type(sid, sid, lid, to_lid)
                    minutes, source, note = self._transfer_time(
                        sid, sid, lid, to_lid, transfer_type, mode
                    )
                    relax(
                        ("R", sid, to_lid),
                        time + minutes,
                        node,
                        {
                            "type": "transfer",
                            "station_id": sid,
                            "minutes": minutes,
                            "from_line": lid,
                            "to_line": to_lid,
                            "transfer_type": transfer_type,
                            "source": source,
                            "note": note,
                        },
                    )
                # Walk to a linked station (e.g. 城际站 -> 地铁站, or the
                # reverse) and then board a line there.
                for other, ttype in self.links.get(sid, []):
                    for to_lid in sorted(self.lines_at_station.get(other, set())):
                        transfer_type = self._hk_transfer_type(sid, other, lid, to_lid)
                        if transfer_type == "in_station":
                            transfer_type = ttype
                        minutes, source, note = self._transfer_time(
                            sid, other, lid, to_lid, transfer_type, mode
                        )
                        relax(
                            ("R", other, to_lid),
                            time + minutes,
                            node,
                            {
                                "type": "walk",
                                "from": sid,
                                "to": other,
                                "minutes": minutes,
                                "from_line": lid,
                                "to_line": to_lid,
                                "transfer_type": transfer_type,
                                "source": source,
                                "note": note,
                            },
                        )

        candidates: list[tuple[float, tuple[str, str, str]]] = []
        for lid in sorted(self.lines_at_station.get(destination, set())):
            for kind in ("S", "R"):
                node = (kind, destination, lid)
                if node in dist:
                    candidates.append((dist[node], node))
        if not candidates:
            raise LookupError("no journey found")
        arrival, final_node = min(candidates, key=lambda x: x[0])

        actions: list[dict] = []
        node = final_node
        while node != start_node:
            parent, action = prev[node]
            actions.append(action)
            node = parent
        actions.reverse()
        actions = [a for a in actions if a.get("type") != "start"]

        legs: list[dict] = []
        for action in actions:
            if action["type"] == "ride":
                legs.append(
                    {
                        "type": "ride",
                        "mode": action["mode"],
                        "line_id": action["line_id"],
                        "line_name": action["line_name"],
                        "service_class": action.get("service_class", "metro"),
                        "color": action["color"],
                        "trip_code": action["trip_code"],
                        "from": self._station_brief(action["from"]),
                        "to": self._station_brief(action["to"]),
                        "depart": format_minutes(action["depart"]),
                        "arrive": format_minutes(action["arrive"]),
                        "wait_min": round(max(0.0, action["depart"] - action["board_ready"]), 1),
                        "stops": action["stops"],
                        "stop_ids": action.get("stop_ids", [action["from"]] + [action["to"]]),
                    }
                )
            elif action["type"] == "transfer":
                legs.append(
                    {
                        "type": "transfer",
                        "mode": "transfer",
                        "station": self._station_brief(action["station_id"]),
                        "minutes": round(action["minutes"], 1),
                        "from_line": self._line_name(action.get("from_line")),
                        "to_line": self._line_name(action.get("to_line")),
                        "transfer_type": action.get("transfer_type", "in_station"),
                        "source": action.get("source", "默认"),
                        "note": action.get("note", ""),
                    }
                )
            else:
                legs.append(
                    {
                        "type": "walk",
                        "mode": "walk",
                        "from": self._station_brief(action["from"]),
                        "to": self._station_brief(action["to"]),
                        "minutes": round(action["minutes"], 1),
                        "from_line": self._line_name(action.get("from_line")),
                        "to_line": self._line_name(action.get("to_line")),
                        "transfer_type": action.get("transfer_type", "in_station"),
                        "source": action.get("source", "默认"),
                        "note": action.get("note", ""),
                    }
                )

        # Merge adjacent display legs where possible.
        merged: list[dict] = []
        for leg in legs:
            if (
                merged
                and merged[-1].get("type") == "transfer"
                and leg.get("type") == "walk"
                and merged[-1]["station"]["id"] == leg["from"]["id"]
            ):
                merged[-1] = {
                    "type": "transfer",
                    "mode": "walk+transfer",
                    "station": merged[-1]["station"],
                    "to": leg["to"],
                    "minutes": round(merged[-1]["minutes"] + leg["minutes"], 1),
                    "from_line": merged[-1].get("from_line", ""),
                    "to_line": leg.get("to_line", ""),
                    "transfer_type": leg.get("transfer_type", "in_station"),
                    "source": leg.get("source", "默认"),
                    "note": leg.get("note", ""),
                }
            elif (
                merged
                and merged[-1].get("type") == "walk"
                and leg.get("type") == "walk"
                and merged[-1]["to"]["id"] == leg["from"]["id"]
            ):
                merged[-1] = {
                    "type": "walk",
                    "mode": "walk",
                    "from": merged[-1]["from"],
                    "to": leg["to"],
                    "minutes": round(merged[-1]["minutes"] + leg["minutes"], 1),
                    "from_line": merged[-1].get("from_line", ""),
                    "to_line": leg.get("to_line", ""),
                    "transfer_type": leg.get("transfer_type", "in_station"),
                    "source": leg.get("source", "默认"),
                    "note": leg.get("note", ""),
                }
            else:
                merged.append(leg)

        rides = [leg for leg in merged if leg["type"] == "ride"]
        transfers = max(0, len(rides) - 1)
        boarding_buffer = (
            45.0
            if any(
                ride["from"]["id"] == self.hk_west_kowloon
                and self.line_meta.get(ride.get("line_id", ""), {}).get("hk_g")
                for ride in rides
            )
            else 0.0
        )
        return {
            "origin": self._station_brief(origin),
            "destination": self._station_brief(destination),
            "departure_time": departure_time,
            "arrival_time": format_minutes(arrival),
            "duration_min": round(arrival - start_min, 1),
            "transfers": transfers,
            "transfer_mode": mode,
            "boarding_buffer_min": boarding_buffer if boarding_buffer else 0,
            "legs": merged,
        }

    def plan_arrive_by(
        self,
        origin: str,
        destination: str,
        arrival_time: str,
        weekday: bool = True,
        transfer_mode: str = "walk",
    ) -> dict:
        """Find the latest departure that arrives no later than arrival_time.

        The forward earliest-arrival function is monotonic in departure time,
        so a minute-level binary search over the existing forward planner is
        exact at the timetable's minute resolution.  This reuses the complete
        line-aware/transfer logic instead of maintaining a second reverse graph.
        """
        if transfer_mode not in {"walk", "run"}:
            raise ValueError("transfer_mode must be 'walk' or 'run'")
        deadline = parse_hhmm(arrival_time)
        low, high = 0, deadline
        best: dict | None = None
        best_departure = 0
        while low <= high:
            mid = (low + high) // 2
            try:
                journey = self.plan(
                    origin,
                    destination,
                    format_minutes(mid),
                    weekday=weekday,
                    transfer_mode=transfer_mode,
                )
            except LookupError:
                high = mid - 1
                continue
            arrival = mid + journey["duration_min"]
            if arrival <= deadline + 1e-6:
                best = journey
                best_departure = mid
                low = mid + 1
            else:
                high = mid - 1
        if best is None:
            raise LookupError("no journey found by this arrival time")
        best["departure_time"] = format_minutes(best_departure)
        best["time_mode"] = "arrive"
        best["arrive_by"] = arrival_time
        return best


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("origin")
    parser.add_argument("destination")
    parser.add_argument("--time", default="08:00")
    parser.add_argument("--transfer-mode", choices=["walk", "run"], default="walk")
    args = parser.parse_args()
    router = JourneyRouter()
    print(
        json.dumps(
            router.plan(args.origin, args.destination, args.time, transfer_mode=args.transfer_mode),
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
