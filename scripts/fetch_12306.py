#!/usr/bin/env python3
"""Collect C/S train services, G/T/D Hong Kong West Kowloon services, and station boards from 12306.

C/S trips cover the six Guangdong Intercity lines and the three-city national-rail
corridors.  G/T/D trips that start or end at Hong Kong West Kowloon are also collected
so the map can show every direct service from Guangzhou/Shenzhen/Dongguan to Hong Kong.

Usage:
    uv run python scripts/fetch_12306.py [--date YYYYMMDD] [--refresh]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import re
import sys
import time
from pathlib import Path

import httpx

from railwaytimetable.bus_lines import BUS_STATION_NAMES

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw" / "12306"
BOARDS = RAW / "boards"
TRAINS = RAW / "trains"
STATION_JS = ROOT / "data" / "raw" / "station_name.js"

BASE = "https://mobile.12306.cn/wxxcx/wechat"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36",
    "Referer": "https://mobile.12306.cn/",
    "Content-Type": "application/x-www-form-urlencoded",
}
CITIES = {"广州", "深圳", "东莞"}


def load_stations() -> list[dict]:
    """Return the core three-city stations plus every bus-style station.

    The bus-style station list intentionally reaches into Foshan, Huizhou,
    Zhaoqing and Qingyuan so that the six Guangdong Intercity lines can be
    rebuilt in full.
    """
    text = STATION_JS.read_text(encoding="utf-8")
    out = []
    seen = set()
    for item in text.split("@")[1:]:
        parts = item.split("|")
        if len(parts) <= 8:
            continue
        name = parts[1]
        if parts[7] in CITIES or name in BUS_STATION_NAMES:
            key = parts[2]
            if key in seen:
                continue
            seen.add(key)
            out.append({"name": name, "telecode": parts[2], "city": parts[7]})
    return out


async def request_json(client: httpx.AsyncClient, path: str, data: dict, retries: int = 4) -> dict:
    last_exc: Exception | None = None
    for attempt in range(retries):
        try:
            r = await client.post(f"{BASE}{path}", data=data, timeout=45)
            r.raise_for_status()
            payload = r.json()
            if payload.get("status") or payload.get("data") is not None:
                return payload
            last_exc = RuntimeError(f"API status false: {payload}")
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
        await asyncio.sleep(1.2 * (attempt + 1) + random.random() * 0.4)
    raise RuntimeError(f"request failed for {path} {data}: {last_exc}")


async def fetch_boards(stations: list[dict], date: str, concurrency: int = 2) -> dict[str, dict]:
    BOARDS.mkdir(parents=True, exist_ok=True)
    sem = asyncio.Semaphore(concurrency)
    results: dict[str, dict] = {}
    failures: list[str] = []

    async def one(st: dict) -> None:
        code = st["telecode"]
        path = BOARDS / f"{code}.json"
        if path.exists():
            results[code] = json.loads(path.read_text(encoding="utf-8"))
            return
        async with sem:
            try:
                payload = await request_json(
                    client,
                    "/bigScreen/queryTrainByStation",
                    {"train_start_date": date, "train_station_code": code},
                )
            except Exception as exc:  # noqa: BLE001
                print(f"[board] {code} {st['name']} FAILED: {exc}", file=sys.stderr)
                failures.append(f"board {code} {st['name']}")
                return
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            results[code] = payload
            print(f"[board] {code} {st['name']}: {len(payload.get('data') or [])} trains")

    async with httpx.AsyncClient(headers=HEADERS, follow_redirects=True) as client:
        await asyncio.gather(*(one(s) for s in stations))
    if failures:
        raise RuntimeError(f"{len(failures)} station board requests failed; refusing partial update")
    return results


def collect_train_codes(boards: dict[str, dict]) -> list[str]:
    codes: set[str] = set()
    for payload in boards.values():
        for row in payload.get("data") or []:
            code = str(row.get("station_train_code") or "")
            if re.match(r"^[CS]\d", code):
                codes.add(code)
                continue
            if not re.match(r"^[GDT]\d", code):
                continue
            start = (row.get("start_station_name") or "").replace(" ", "")
            end = (row.get("end_station_name") or "").replace(" ", "")
            if "香港西九龙" in {start, end}:
                codes.add(code)
    return sorted(codes)


async def fetch_trains(codes: list[str], date: str, concurrency: int = 2) -> None:
    TRAINS.mkdir(parents=True, exist_ok=True)
    sem = asyncio.Semaphore(concurrency)
    done = 0
    failures: list[str] = []

    async def one(code: str) -> None:
        nonlocal done
        path = TRAINS / f"{code}_{date}.json"
        if path.exists():
            done += 1
            return
        async with sem:
            try:
                payload = await request_json(
                    client,
                    "/main/travelServiceQrcodeTrainInfo",
                    {"trainCode": code, "startDay": date},
                )
            except Exception as exc:  # noqa: BLE001
                print(f"[train] {code} FAILED: {exc}", file=sys.stderr)
                failures.append(code)
                return
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            done += 1
            if done % 20 == 0:
                print(f"[train] {done}/{len(codes)} fetched")

    async with httpx.AsyncClient(headers=HEADERS, follow_redirects=True) as client:
        await asyncio.gather(*(one(c) for c in codes))
    print(f"[train] finished {done}/{len(codes)}")
    if failures:
        raise RuntimeError(f"{len(failures)} train requests failed; refusing partial update")


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", default="20261222", help="service date, YYYYMMDD")
    parser.add_argument("--concurrency", type=int, default=2)
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="delete cached station boards and target-date train files before fetching",
    )
    args = parser.parse_args()

    if args.refresh:
        for path in BOARDS.glob("*.json"):
            path.unlink()
        for path in TRAINS.glob(f"*_{args.date}.json"):
            path.unlink()
        print(f"refresh: cleared cached boards and {args.date} train files")

    stations = load_stations()
    print(f"{len(stations)} stations in Guangzhou/Shenzhen/Dongguan")
    boards = await fetch_boards(stations, args.date, args.concurrency)
    codes = collect_train_codes(boards)
    print(f"{len(codes)} unique C/S and HK G/T/D train codes found at station boards")
    await fetch_trains(codes, args.date, args.concurrency)


if __name__ == "__main__":
    asyncio.run(main())
