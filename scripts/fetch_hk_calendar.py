#!/usr/bin/env python3
"""Fetch a multi-day calendar of direct G/T/D trains to Hong Kong West Kowloon.

Some cross-border G/T/D services do not run every day.  This script scans the 13
Guangzhou/Shenzhen/Dongguan stations that can have direct West Kowloon service
over a rolling window (default 14 days), records which dates each train runs,
and uses one full 12306 train detail to build the station-by-station timetable.

It complements ``fetch_12306.py``: the daily fetch still supplies the current
day's C/S and G/T/D trips for the planner, while this calendar is the "what runs
this week" catalogue.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

import httpx

# Make a sibling script importable when run as `python scripts/...`.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from fetch_12306 import BASE, HEADERS, RAW, STATION_JS, TRAINS, request_json  # noqa: E402
from build_network import HK_G_CORRIDORS, get_train_stops, normalise_stop  # noqa: E402
from railwaytimetable.bus_lines import BUS_LINES  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
CALENDAR_RAW = RAW / "hk_calendar"
PROCESSED = ROOT / "data" / "processed"
CITIES = {"广州", "深圳", "东莞"}
DESTINATION = "香港西九龙"

CALENDAR_STATIONS = sorted(
    {name for line in HK_G_CORRIDORS for name in line["stations"]} - {DESTINATION}
)


def load_station_info() -> dict[str, dict]:
    text = STATION_JS.read_text(encoding="utf-8")
    out = {}
    for item in text.split("@")[1:]:
        p = item.split("|")
        if len(p) > 8:
            out[p[1]] = {"telecode": p[2], "city": p[7]}
    return out


def parse_date(value: str) -> datetime:
    return datetime.strptime(value, "%Y%m%d")


def hhmm(minutes: int | None) -> str | None:
    if minutes is None:
        return None
    h, m = divmod(int(minutes), 60)
    return f"{h:02d}:{m:02d}"


def assign_line(names: list[str]) -> dict:
    priority = []
    if "广州北" in names:
        priority = ["ic:hk_g_guangzhoubei", "ic:hk_g_guangshengg"]
    elif "广州东" in names:
        priority = ["ic:hk_g_guangzhoudong", "ic:hk_g_guangshengg"]
    elif "深圳坪山" in names:
        priority = ["ic:hk_g_shenzhenpingshan", "ic:hk_g_guangshengg"]
    elif "东莞南" in names:
        priority = ["ic:hk_g_dongguannan", "ic:hk_g_guangshengg"]
    else:
        priority = ["ic:hk_g_guangshengg"]
    by_id = {c["id"]: c for c in HK_G_CORRIDORS}
    for lid in priority:
        line = by_id[lid]
        if all(n in line["stations"] for n in names):
            return line
    for line in HK_G_CORRIDORS:
        if all(n in line["stations"] for n in names):
            return line
    raise RuntimeError(f"no virtual HK line contains {names}")


async def fetch_boards(station_info: dict[str, dict], dates: list[str], concurrency: int) -> dict[str, dict[str, dict]]:
    """date -> telecode -> board payload."""
    sem = asyncio.Semaphore(concurrency)
    tasks = []
    async with httpx.AsyncClient(headers=HEADERS, follow_redirects=True) as client:
        async def one(date: str, name: str) -> None:
            code = station_info[name]["telecode"]
            path = CALENDAR_RAW / "boards" / date / f"{code}.json"
            if path.exists():
                return
            async with sem:
                payload = await request_json(
                    client,
                    "/bigScreen/queryTrainByStation",
                    {"train_start_date": date, "train_station_code": code},
                )
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
                print(f"[calendar board] {date} {code} {name}: {len(payload.get('data') or [])} trains")
        tasks = [one(d, name) for d in dates for name in CALENDAR_STATIONS]
        await asyncio.gather(*tasks)


async def ensure_details(codes_by_date: dict[str, set[str]], dates: list[str], concurrency: int) -> dict[str, tuple[str, dict]]:
    """Return code -> (detail_date, payload), reusing current-day train files."""
    sem = asyncio.Semaphore(concurrency)
    result: dict[str, tuple[str, dict]] = {}

    def find_cached(code: str) -> tuple[str, dict] | None:
        for d in dates:
            for path in (TRAINS / f"{code}_{d}.json", CALENDAR_RAW / "trains" / f"{code}_{d}.json"):
                if path.exists():
                    return d, json.loads(path.read_text(encoding="utf-8"))
        return None

    missing = []
    for code in sorted({c for codes in codes_by_date.values() for c in codes}):
        cached = find_cached(code)
        if cached:
            result[code] = cached
        else:
            missing.append(code)

    async with httpx.AsyncClient(headers=HEADERS, follow_redirects=True) as client:
        async def one(code: str) -> None:
            # Use the first date on which this code appears.
            date = next(d for d in dates if code in codes_by_date.get(d, set()))
            async with sem:
                payload = await request_json(
                    client,
                    "/main/travelServiceQrcodeTrainInfo",
                    {"trainCode": code, "startDay": date},
                )
                path = CALENDAR_RAW / "trains" / f"{code}_{date}.json"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
                result[code] = (date, payload)
                print(f"[calendar train] {code} {date}")
        await asyncio.gather(*(one(code) for code in missing))
    return result


def build_calendar(dates: list[str], codes_by_date: dict[str, set[str]], details: dict[str, tuple[str, dict]], station_info: dict[str, dict]) -> dict:
    per_station: dict[str, dict[str, dict]] = defaultdict(dict)
    for code, (_detail_date, payload) in sorted(details.items()):
        td = payload.get("data", {}).get("trainDetail", {})
        stops = [normalise_stop(s) for s in get_train_stops(payload)]
        if not stops or stops[-1]["name"] != DESTINATION:
            continue
        names = [s["name"] for s in stops]
        scope = [s for s in stops if s["name"] == DESTINATION or station_info.get(s["name"], {}).get("city") in CITIES]
        if not scope or scope[-1]["name"] != DESTINATION:
            continue
        line = assign_line([s["name"] for s in scope])
        service_dates = sorted(d for d in dates if code in codes_by_date.get(d, set()))
        if not service_dates:
            continue
        arrival = stops[-1]["arr"]
        for stop in scope[:-1]:
            name = stop["name"]
            if name == DESTINATION or stop["dep"] is None:
                continue
            item = {
                "train_code": code,
                "line_name": line["name"],
                "from_station": name,
                "depart": hhmm(stop["dep"]),
                "arrive": hhmm(arrival),
                "duration_min": int(arrival - stop["dep"]),
                "dates": service_dates,
            }
            old = per_station[name].get(code)
            if old is None or item["depart"] < old["depart"]:
                per_station[name][code] = item
    stations = []
    for name in sorted(per_station, key=lambda n: (station_info.get(n, {}).get("city", ""), n)):
        trains = sorted(per_station[name].values(), key=lambda x: (x["depart"], x["train_code"]))
        stations.append({"name": name, "city": station_info.get(name, {}).get("city", ""), "trains": trains})
    return {
        "window": dates,
        "destination": DESTINATION,
        "stations": stations,
        "source": "12306 station boards + train details",
    }


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", required=True, help="first date, YYYYMMDD")
    parser.add_argument("--days", type=int, default=14)
    parser.add_argument("--concurrency", type=int, default=4)
    args = parser.parse_args()

    station_info = load_station_info()
    start = parse_date(args.start)
    dates = [(start + timedelta(days=i)).strftime("%Y%m%d") for i in range(args.days)]
    print(f"calendar window: {dates[0]} .. {dates[-1]} ({len(dates)} days), {len(CALENDAR_STATIONS)} stations")

    await fetch_boards(station_info, dates, args.concurrency)
    codes_by_date: dict[str, set[str]] = {d: set() for d in dates}
    for d in dates:
        for name in CALENDAR_STATIONS:
            code = station_info[name]["telecode"]
            payload = json.loads((CALENDAR_RAW / "boards" / d / f"{code}.json").read_text(encoding="utf-8"))
            for row in payload.get("data") or []:
                train_code = str(row.get("station_train_code") or "")
                if not re.match(r"^[GDT]\d", train_code):
                    continue
                if (row.get("end_station_name") or "").replace(" ", "") == DESTINATION:
                    codes_by_date[d].add(train_code)
    union = sorted({c for s in codes_by_date.values() for c in s})
    print(f"union direct-to-HK G/T/D codes: {len(union)}")
    # The daily fetch may have a code's detail, but if it is not present for any
    # window date, fetch it at its first running date.
    details = await ensure_details(codes_by_date, dates, args.concurrency)
    calendar = build_calendar(dates, codes_by_date, details, station_info)
    PROCESSED.mkdir(parents=True, exist_ok=True)
    path = PROCESSED / "hk_calendar.json"
    path.write_text(json.dumps(calendar, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"wrote {path} with {len(calendar['stations'])} stations and {sum(len(s['trains']) for s in calendar['stations'])} station-train rows")


if __name__ == "__main__":
    asyncio.run(main())
