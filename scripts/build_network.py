#!/usr/bin/env python3
"""Build the station table and the first network/timetable extracts.

Sources
-------
* 12306 mini-program API: C/S and HK G/T/D train stop sequences and times.
* OpenStreetMap: WGS-84 coordinates for intercity railway stations, Dongguan
  metro stations, and the MTR route/station network (data/raw/hk_mtr.json).
* MetroEditor example data (Apache-2.0, updated 2026-06-30): current metro
  line order, colours, maximum speeds and station coordinates for Guangzhou
  and Shenzhen.  Only the sections inside Guangzhou/Dongguan/Shenzhen are kept.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path

from railwaytimetable.bus_lines import BUS_LINES
from railwaytimetable.geo import gcj02_to_wgs84, wgs84_to_gcj02

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
PROCESSED = ROOT / "data" / "processed"
SOURCES = ROOT / "data" / "sources"
TRAINS = RAW / "12306" / "trains"
STATION_JS = RAW / "station_name.js"
HK_MTR = RAW / "hk_mtr.json"
METRO_SRC = SOURCES / "metroeditor"

CITIES = {"广州", "深圳", "东莞"}

# The two Guangzhou Metro lines that cross into Foshan are kept complete,
# because they are part of the Guangzhou Metro network.  The CSV's city
# column is inconsistent for these stations, so the boundary stations are
# listed explicitly.  They are flagged in_scope=false in the output.
GZ_FOSHAN_BY_LINE = {
    "G7": {"美的大道", "北滘公园", "美的", "南涌", "锦龙", "陈村", "陈村北"},
    "GF": {
        "菊树", "龙溪", "金融高新区", "千灯湖", "𧒽岗", "南桂路", "桂城", "朝安",
        "普君北路", "祖庙", "同济路", "季华园", "魁奇路", "澜石", "世纪莲", "东平", "新城东",
    },
}
DATE = "20261222"

# ---------------------------------------------------------------------------
# Corridor definitions.  The lists are south-to-north / west-to-east as
# appropriate.  They are also the set of stations that survives truncation.
# ---------------------------------------------------------------------------
# Bus-style Guangdong Intercity lines (card/QR payment) are imported complete
# from railwaytimetable.bus_lines.  The remaining corridors are C/S services
# that are only sold through 12306 railway ticketing.
TICKET_CORRIDORS = [
    {
        "id": "ic:guangshen",
        "name": "广深铁路（C字头）",
        "short": "广深铁路",
        "color": "#1f5fbf",
        "service_class": "ticket_12306",
        "dedicated": True,
        "stations": ["广州北", "广州白云", "广州", "广州东", "广州新塘", "东莞", "常平", "樟木头", "平湖", "深圳"],
    },
    {
        "id": "ic:guangshengg",
        "name": "广深港高铁（C字头）",
        "short": "广深港高铁",
        "color": "#c1121f",
        "service_class": "ticket_12306",
        "dedicated": False,
        "stations": ["广州南", "南沙北", "虎门", "光明城", "深圳北"],
    },
    {
        "id": "ic:ganshen",
        "name": "赣深高铁（C字头）",
        "short": "赣深高铁",
        "color": "#6a4c93",
        "service_class": "ticket_12306",
        "dedicated": False,
        "stations": ["东莞南", "深圳北"],
    },
    {
        "id": "ic:xiashen",
        "name": "厦深铁路（C字头）",
        "short": "厦深铁路",
        "color": "#2d6a4f",
        "service_class": "ticket_12306",
        "dedicated": False,
        "stations": ["深圳北", "深圳坪山"],
    },
]

CORRIDORS = list(BUS_LINES) + TICKET_CORRIDORS

# Virtual G/T/D through-lines to Hong Kong West Kowloon.  A through train is
# represented on one of these lines by its in-scope stop pattern; the lines
# share the common Shenzhen North/Futian/West Kowloon tail.  This avoids
# inventing a separate line for every 58 stop patterns while still keeping
# through trains on a single ride.
HK_G_CORRIDORS = [
    {
        "id": "ic:hk_g_guangshengg",
        "name": "广深港高铁（香港西九龙）",
        "short": "广深港G",
        "color": "#b91c1c",
        "service_class": "ticket_12306",
        "dedicated": False,
        "hk_g": True,
        "stations": ["广州南", "南沙北", "虎门", "光明城", "深圳北", "福田", "香港西九龙"],
    },
    {
        "id": "ic:hk_g_guangzhoudong",
        "name": "广州东—香港西九龙",
        "short": "广州东—香港西九龙",
        "color": "#b91c1c",
        "service_class": "ticket_12306",
        "dedicated": False,
        "hk_g": True,
        "stations": ["广州东", "广州新塘", "东莞", "常平", "东莞南", "光明城", "深圳北", "福田", "香港西九龙"],
    },
    {
        "id": "ic:hk_g_dongguannan",
        "name": "东莞南—香港西九龙",
        "short": "东莞南—香港西九龙",
        "color": "#b91c1c",
        "service_class": "ticket_12306",
        "dedicated": False,
        "hk_g": True,
        "stations": ["东莞南", "深圳北", "福田", "香港西九龙"],
    },
    {
        "id": "ic:hk_g_shenzhenpingshan",
        "name": "深圳坪山—香港西九龙",
        "short": "深圳坪山—香港西九龙",
        "color": "#b91c1c",
        "service_class": "ticket_12306",
        "dedicated": False,
        "hk_g": True,
        "stations": ["深圳坪山", "深圳北", "福田", "香港西九龙"],
    },
    {
        "id": "ic:hk_g_guangzhoubei",
        "name": "广州北—香港西九龙",
        "short": "广州北—香港西九龙",
        "color": "#b91c1c",
        "service_class": "ticket_12306",
        "dedicated": False,
        "hk_g": True,
        "stations": ["广州北", "广州南", "南沙北", "虎门", "光明城", "深圳北", "福田", "香港西九龙"],
    },
]

ALL_CORRIDORS = list(BUS_LINES) + TICKET_CORRIDORS + HK_G_CORRIDORS

SERVICE_CLASS_LABELS = {
    "bus_intercity": "广州城际",
    "ticket_12306": "国铁",
    "both": "广州城际+国铁",
    "metro": "地铁",
}

# Official rail<->metro interchanges (as of 2026-12).  Keyed by 12306 station name.
RAIL_TO_METRO = {
    "广州": [("广州", "广州火车站")],
    "广州东": [("广州", "广州东站")],
    "广州白云": [("广州", "广州白云站")],
    "广州北": [("广州", "广州北站")],
    "广州南": [("广州", "广州南站")],
    "番禺": [("广州", "广州南站")],
    "广州长隆": [("广州", "汉溪长隆", "out_of_station")],
    "大石东": [("广州", "大石")],
    "官桥北": [("广州", "官桥")],  # 官桥 metro is not open as of 2026-12-21; link is filtered out below
    "琶洲": [("广州", "琶洲")],
    "科韵路": [("广州", "科韵路")],
    "龙洞": [("广州", "龙洞")],
    "竹料": [("广州", "竹料")],
    "九佛": [("广州", "新南")],
    "镇龙": [("广州", "镇龙")],
    "白云机场北": [("广州", "机场北(T2)")],
    "花都": [("广州", "广州北站")],
    "新塘南": [("广州", "新塘")],
    "广州新塘": [("广州", "新塘")],
    "南沙北": [("广州", "庆盛")],
    "陈村": [("佛山", "陈村", "out_of_station")],
    "东莞": [("东莞", "东莞火车站")],
    "东莞西": [("东莞", "东莞西站")],
    "西平西": [("东莞", "西平")],
    "东城南": [("东莞", "东城南站")],
    "虎门北": [("东莞", "虎门火车站")],
    "虎门": [("东莞", "虎门火车站")],
    "福海西": [("深圳", "福海西")],
    "平湖": [("深圳", "平湖")],
    "深圳": [("深圳", "罗湖")],
    "深圳北": [("深圳", "深圳北站")],
    "福田": [("深圳", "福田")],
    "深圳机场": [("深圳", "机场")],
    "深圳机场北": [("深圳", "机场北")],
    "光明城": [("深圳", "光明城")],
    "深圳坪山": [("深圳", "坪山")],
    # Hong Kong West Kowloon is connected by footbridge to Austin (Tuen Ma Line)
    # and Kowloon (Tung Chung Line / Airport Express) stations.
    "香港西九龙": [("香港", "柯士甸"), ("香港", "九龙", "out_of_station")],
}

# Metro lines to use.  F2/F3 are Foshan-only metro lines and are outside the
# three-city scope; F4/F11/G24 are future lines; G8/G12/G13/G14/G18/G22 have
# future sections that are excluded below.
GZ_KEEP = {"G1", "G2", "G3", "G4", "G5", "G6", "G7", "G8", "G9", "G10", "G11", "G12", "G13", "G14", "G18", "G21", "G22", "GF", "APM"}
SZ_KEEP = None  # all currently-defined Shenzhen lines

def parse_open_time(path: Path) -> dict[str, tuple[str, str]]:
    """Read the OPEN_TIME block from a MetroEditor model file."""
    out: dict[str, tuple[str, str]] = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        m = re.match(r"OPEN_TIME\s+(\S+)\s+(\d{2}:\d{2})\s+(\d{2}:\d{2})", line)
        if m:
            out[m.group(1)] = (m.group(2), m.group(3))
    return out


DG_LINES = [
    {
        "id": "1",
        "name": "1号线",
        "color": "#2d8fcb",
        "maxspeed": 120,
        "stations": [
            "东莞西站", "厚德", "昌平", "人民医院", "曲海", "坝头", "元美", "中心广场", "市民中心",
            "立新", "东城南站", "同沙公园", "牛山", "连平", "大岭山", "金桔", "广东医大",
            "松山湖", "松佛", "大朗", "荔香公园", "凤山", "黄江", "黄牛埔", "梅塘",
        ],
    },
    {
        "id": "2",
        "name": "2号线",
        "color": "#e60012",
        "maxspeed": 120,
        "stations": [
            "东莞火车站", "茶山", "榴花公园", "下桥", "天宝", "东城", "旗峰公园", "鸿福路", "西平",
            "蛤地", "陈屋", "寮厦", "珊美", "展览中心", "虎门火车站",
        ],
    },
]

DG_METRO_CITY = "东莞"

# Operating-model parameters used by the timetable/router layer.  They are
# deliberately separate from the source topology: headways are weekday
# peak/off-peak values, and average speeds are commercial speeds (not design
# speeds).  The resulting metro trips are a frequency model, not a full
# published run graph.
METRO_HEADWAYS = {
    # Guangzhou
    "G1": (3.0, 5.0), "G2": (3.0, 5.0), "G3": (3.0, 5.0), "G4": (5.0, 7.0),
    "G5": (3.0, 5.0), "G6": (4.0, 6.0), "G7": (4.0, 6.0), "G8": (3.0, 5.0),
    "G9": (6.0, 8.0), "G10": (6.0, 8.0), "G11": (4.0, 6.0), "G12": (6.0, 8.0),
    "G13": (6.0, 8.0), "G14": (6.0, 8.0), "G18": (6.0, 8.0), "G21": (6.0, 8.0),
    "G22": (6.0, 8.0), "GF": (4.0, 6.0), "APM": (5.0, 8.0),
    # Shenzhen
    "SZ1": (3.0, 5.0), "SZ2_8": (4.0, 6.0), "SZ3": (4.0, 6.0), "SZ4": (4.0, 6.0),
    "SZ5": (4.0, 6.0), "SZ6": (5.0, 7.0), "SZ6_Z": (7.0, 10.0), "SZ7": (5.0, 7.0),
    "SZ9": (5.0, 7.0), "SZ10": (5.0, 7.0), "SZ11": (4.0, 6.0), "SZ12": (5.0, 7.0),
    "SZ13": (6.0, 8.0), "SZ14": (6.0, 8.0), "SZ16": (6.0, 8.0), "SZ20": (8.0, 10.0),
    # Dongguan
    "1": (6.0, 8.0), "2": (6.0, 8.0),
}
METRO_AVG_SPEED_KMH = {
    "G1": 32, "G2": 33, "G3": 35, "G4": 38, "G5": 35, "G6": 32, "G7": 32,
    "G8": 32, "G9": 40, "G10": 36, "G11": 30, "G12": 30, "G13": 40, "G14": 45,
    "G18": 80, "G21": 45, "G22": 60, "GF": 32, "APM": 22,
    "SZ1": 34, "SZ2_8": 36, "SZ3": 40, "SZ4": 36, "SZ5": 36, "SZ6": 42,
    "SZ6_Z": 35, "SZ7": 36, "SZ9": 36, "SZ10": 36, "SZ11": 50, "SZ12": 36,
    "SZ13": 40, "SZ14": 55, "SZ16": 35, "SZ20": 35,
    "1": 40, "2": 40,
}
DEFAULT_SERVICE = ("06:00", "23:00")
DEFAULT_DG_SERVICE = ("06:30", "23:00")


# ---------------------------------------------------------------------------
# Small utilities
# ---------------------------------------------------------------------------
def load_station_info() -> dict[str, dict]:
    text = STATION_JS.read_text(encoding="utf-8")
    out = {}
    for item in text.split("@")[1:]:
        p = item.split("|")
        if len(p) > 8:
            out[p[1]] = {"telecode": p[2], "city": p[7]}
    return out


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def parse_metro_model(path: Path) -> dict[str, dict]:
    """Parse the LINE/DIRECTION part of MetroEditor's .m format.

    The file has a ``%IF SHOW_FUTURE_LINES`` section which merges future
    sections into current lines.  We deliberately stop before it, and then
    drop any direction explicitly marked FUTURE.
    """
    text = path.read_text(encoding="utf-8-sig")
    lines = text.splitlines()
    if any("%IF SHOW_FUTURE_LINES" in line for line in lines):
        lines = lines[: next(i for i, line in enumerate(lines) if "%IF SHOW_FUTURE_LINES" in line)]

    model: dict[str, dict] = {}
    cur_line: str | None = None
    cur_dir: dict | None = None

    def close_dir() -> None:
        nonlocal cur_dir
        if cur_dir is not None and cur_dir["stops"]:
            model[cur_line]["dirs"].append(cur_dir)
        cur_dir = None

    for line in lines:
        m = re.match(r"\s*LINE_DEFINE\s+(\S+)\s*$", line)
        if m:
            close_dir()
            cur_line = m.group(1)
            model[cur_line] = {"name": None, "color": None, "maxspeed": None, "dirs": []}
            continue
        if cur_line is None:
            continue
        m = re.match(r"\s*NAME\s+'([^']+)'", line)
        if m and model[cur_line]["name"] is None:
            model[cur_line]["name"] = m.group(1)
        m = re.match(r"\s*COLOR\s+'([^']+)'", line)
        if m and model[cur_line]["color"] is None:
            model[cur_line]["color"] = m.group(1)
        m = re.match(r"\s*MAXSPEED\s+([\d.]+)", line)
        if m and model[cur_line]["maxspeed"] is None:
            model[cur_line]["maxspeed"] = float(m.group(1))
        m = re.match(r"\s*DIRECTION_DEFINE\s+(\S+)", line)
        if m:
            close_dir()
            cur_dir = {"id": m.group(1), "stops": [], "dist": [], "future": False, "loop": None}
            continue
        if cur_dir is None:
            continue
        if "FUTURE" in line:
            cur_dir["future"] = True
        m = re.search(r"STATIONS\s+\[([^\]]*)\]", line, re.S)
        if m:
            cur_dir["stops"] = re.findall(r"'([^']*)'", m.group(1))
        m = re.search(r"DISTANCE\s+\[([^\]]*)\]", line, re.S)
        if m:
            cur_dir["dist"] = [x.strip() for x in m.group(1).split(",")]
        m = re.search(r"LOOP\s+(\w+)", line)
        if m:
            cur_dir["loop"] = m.group(1)
        if re.match(r"\s*END_DEFINE", line):
            close_dir()
    close_dir()
    return model


def load_metro_csv(path: Path) -> dict[tuple[str, str], dict]:
    out = {}
    with path.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            out[(row["城市"], row["站名"])] = {
                "name": row["站名"],
                "city": row["城市"],
                "lon": float(row["经度"]),
                "lat": float(row["纬度"]),
                "lines": [x.strip() for x in row["途经线路"].split(";") if x.strip()],
            }
    return out




def pattern_distances(stops: list[str], raw_dists: list[str], loop: bool, kept: list[str]) -> list[float | None]:
    """Return track distances between consecutive *kept* stops.

    MetroEditor stores one distance per edge; loops also include the closing
    edge.  A few station pairs (e.g. because 官桥 is not yet open) are not
    adjacent in the raw data, so this function walks the original edge chain
    and sums it.  If any edge has no numeric distance, None is returned for
    that segment and the router falls back to a straight-line estimate.
    """
    n = len(stops)
    parsed: list[float | None] = []
    for x in raw_dists:
        x = (x or "").strip()
        if not x or x == "NIL":
            parsed.append(None)
        else:
            try:
                parsed.append(float(x))
            except ValueError:
                parsed.append(None)

    edge_count = n if loop else n - 1
    edges: list[float | None] = []
    for i in range(edge_count):
        edges.append(parsed[i] if i < len(parsed) else None)

    pos = {name: i for i, name in enumerate(stops)}

    def walk(a: str, b: str) -> float | None:
        start, end = pos[a], pos[b]
        i = start
        total = 0.0
        seen = False
        steps = 0
        while True:
            if i >= len(edges):
                break
            d = edges[i]
            if d is None:
                return None
            total += d
            seen = True
            i = (i + 1) % n if loop else i + 1
            steps += 1
            if i == end:
                return total
            if not loop and (i > end or i >= n):
                break
            if steps > n + 1:
                break
        return total if seen else None

    pairs = list(zip(kept, kept[1:]))
    if loop and len(kept) > 1:
        pairs.append((kept[-1], kept[0]))
    return [walk(a, b) for a, b in pairs]

def load_osm_nodes(files: list[Path]) -> list[dict]:
    out: dict[int, dict] = {}
    for path in files:
        data = json.loads(path.read_text(encoding="utf-8"))
        for e in data.get("elements", []):
            if e.get("type") == "node":
                out[e["id"]] = e
    return list(out.values())


def is_metro_osm_node(tags: dict) -> bool:
    if tags.get("station") in {"subway", "light_rail"}:
        return True
    network = tags.get("network", "")
    return any(x in network for x in ("地铁", "轨道交通", "深圳地铁", "广州地铁", "东莞轨道交通"))


def pick_rail_coord(name: str, ref_wgs: tuple[float, float] | None, nodes: list[dict]) -> tuple[dict | None, list[dict]]:
    candidates = []
    for n in nodes:
        t = n.get("tags", {})
        if t.get("railway") not in {"station", "halt"}:
            continue
        if t.get("name") != name:
            continue
        if is_metro_osm_node(t):
            continue
        candidates.append(n)
    if not candidates:
        return None, []
    if len(candidates) == 1 or ref_wgs is None:
        candidates.sort(key=lambda n: n["id"])
        return candidates[0], candidates
    candidates.sort(key=lambda n: haversine_km(ref_wgs[0], ref_wgs[1], n["lat"], n["lon"]))
    return candidates[0], candidates


def fmt_time(value: str) -> int | None:
    value = (value or "").strip()
    if not re.fullmatch(r"\d{4}", value):
        return None
    return int(value[:2]) * 60 + int(value[2:])


def get_train_stops(payload: dict) -> list[dict]:
    td = payload.get("data", {}).get("trainDetail", {})
    return td.get("stopTime") or []


def normalise_stop(stop: dict) -> dict:
    arr_clock = fmt_time(stop.get("arriveTime", ""))
    dep_clock = fmt_time(stop.get("startTime", ""))
    arr = arr_clock
    dep = dep_clock
    if arr is None:
        arr = dep
    if dep is None:
        dep = arr
    day = int(stop.get("dayDifference") or 0)
    # 12306's dayDifference is the date of the *departure* at this stop.
    # For a stop like 常平 arr 23:59 / dep 00:01 next day, the arrival is on
    # the previous day; adding dayDifference to both would produce arr 47:59.
    arr_day = day - 1 if (arr_clock is not None and dep_clock is not None and arr_clock > dep_clock) else day
    if arr is not None:
        arr += arr_day * 1440
    if dep is not None:
        dep += day * 1440
    return {
        "name": re.sub(r"\s+", "", stop.get("stationName", "") or ""),
        "arr": arr,
        "dep": dep,
        "lat": stop.get("lat"),
        "lon": stop.get("lon"),
        "telecode": stop.get("stationTelecode") or stop.get("start_station_telecode"),
    }


# ---------------------------------------------------------------------------
# Intercity
# ---------------------------------------------------------------------------
def build_intercity(station_info: dict[str, dict], osm_nodes: list[dict], date: str):
    corridor_by_id = {c["id"]: c for c in ALL_CORRIDORS}
    all_corridor_by_id = corridor_by_id
    corridor_by_name = {c["name"]: c for c in ALL_CORRIDORS}
    bus_scope = {name for c in CORRIDORS if c["service_class"] == "bus_intercity" for name in c["stations"]}
    ticket_scope = {name for c in CORRIDORS if c["service_class"] == "ticket_12306" for name in c["stations"]}

    def city_of(name: str) -> str | None:
        return station_info.get(name, {}).get("city")

    def lcs_len(a: list[str], b: list[str]) -> int:
        # Longest common subsequence, used to decide whether a train really
        # traverses a corridor (and not merely touches two of its stations).
        if not a or not b:
            return 0
        prev = [0] * (len(b) + 1)
        for x in a:
            cur = [0]
            for j, y in enumerate(b, 1):
                if x == y:
                    cur.append(prev[j - 1] + 1)
                else:
                    cur.append(max(prev[j], cur[-1]))
            prev = cur
        return prev[-1]

    def corridor_uses(train_names: list[str]) -> list[str]:
        # A train uses a corridor when at least one *adjacent* pair of its stops
        # lies on that corridor, in corridor order (either direction).  Looking
        # at adjacent pairs avoids false positives where two shared stations are
        # not connected by that corridor (e.g. a 琶洲→东莞西 train is not a 穗深
        # train merely because it also calls at 竹料 and 东莞西).
        used = []
        for c in CORRIDORS:
            pos = {name: i for i, name in enumerate(c["stations"])}
            for a, b in zip(train_names, train_names[1:]):
                if a in pos and b in pos and pos[a] != pos[b]:
                    used.append(c["id"])
                    break
        return used

    raw_trips: list[dict] = []
    seen_keys = set()
    for path in sorted(TRAINS.glob(f"*_{date}.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        td = payload.get("data", {}).get("trainDetail", {})
        stops = [normalise_stop(s) for s in get_train_stops(payload)]
        if not stops:
            continue
        names = [s["name"] for s in stops]
        key = tuple((s["name"], s["arr"], s["dep"]) for s in stops)
        if key in seen_keys:
            continue

        if not prefix_is_cs(td, names):
            continue
        used = corridor_uses(names)
        if not used:
            continue
        bus_used = any(corridor_by_id[x]["service_class"] == "bus_intercity" for x in used)
        if bus_used:
            # Guangdong Intercity bus-style services are included in full,
            # including their Foshan / Huizhou / Zhaoqing / Qingyuan sections.
            scope_stops = [s for s in stops if s["name"] in bus_scope]
            if len(scope_stops) < 2:
                continue
            service_class = "bus_intercity"
        else:
            # 12306-only C/S services keep the original three-city scope.
            scope_stops = [s for s in stops if s["name"] in ticket_scope]
            if len(scope_stops) < 2:
                continue
            scope_cities = {city_of(s["name"]) for s in scope_stops if city_of(s["name"]) in CITIES}
            cross_city = len(scope_cities) >= 2
            dedicated = any(corridor_by_id[x]["dedicated"] for x in used)
            if not (cross_city or dedicated):
                continue
            service_class = "ticket_12306"
        seen_keys.add(key)
        raw_trips.append(
            {
                "train_code": td.get("stationTrainCodeAll") or td.get("trainCode") or path.stem,
                "train_no": payload.get("data", {}).get("trainNo"),
                "line_ids": used,
                "service_class": service_class,
                "stops": scope_stops,
            }
        )

    # G/T/D through trains touching Hong Kong West Kowloon.  Keep only the
    # three-city + Hong Kong section, and assign each train to the most
    # specific virtual through-line for its stop pattern.
    def is_hk_g(code: str) -> bool:
        # Current-day cross-border services are mostly G; future dates around
        # 2026-12-28 use T-prefixed high-speed through services.
        return bool(re.match(r"^[GDT]\d", code))

    def hk_scope_stop(stop: dict) -> bool:
        name = stop["name"]
        return name == "香港西九龙" or city_of(name) in CITIES

    def assign_hk_g_line(names: list[str]) -> dict | None:
        if "广州北" in names:
            preferred = ["ic:hk_g_guangzhoubei", "ic:hk_g_guangshengg"]
        elif "广州东" in names:
            preferred = ["ic:hk_g_guangzhoudong", "ic:hk_g_guangshengg"]
        elif "深圳坪山" in names:
            preferred = ["ic:hk_g_shenzhenpingshan", "ic:hk_g_guangshengg"]
        elif "东莞南" in names:
            preferred = ["ic:hk_g_dongguannan", "ic:hk_g_guangshengg"]
        else:
            preferred = ["ic:hk_g_guangshengg"]
        for lid in preferred:
            c = corridor_by_id.get(lid)
            if c and all(n in c["stations"] for n in names):
                return c
        # Last-resort: any virtual line that contains all stops.
        for c in HK_G_CORRIDORS:
            if all(n in c["stations"] for n in names):
                return c
        return None

    for path in sorted(TRAINS.glob(f"*_{date}.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        td = payload.get("data", {}).get("trainDetail", {})
        code = str(td.get("stationTrainCodeAll") or td.get("trainCode") or path.stem)
        if not is_hk_g(code):
            continue
        stops = [normalise_stop(s) for s in get_train_stops(payload)]
        if not stops:
            continue
        all_names = [s["name"] for s in stops]
        if "香港西九龙" not in all_names:
            continue
        scope_stops = [s for s in stops if hk_scope_stop(s)]
        if len(scope_stops) < 2 or "香港西九龙" not in {s["name"] for s in scope_stops}:
            continue
        scope_names = [s["name"] for s in scope_stops]
        line = assign_hk_g_line(scope_names)
        if line is None:
            continue
        key = tuple((s["name"], s["arr"], s["dep"]) for s in scope_stops)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        raw_trips.append(
            {
                "train_code": code,
                "train_no": payload.get("data", {}).get("trainNo"),
                "line_ids": [line["id"]],
                "service_class": "ticket_12306",
                "stops": scope_stops,
            }
        )

    # Station membership and coordinates.  Line membership is static (the
    # physical corridor a station lies on), not inherited from every through
    # train that happens to call there.
    station_lines: dict[str, set[str]] = defaultdict(set)
    station_cities: dict[str, str] = {}
    station_tele: dict[str, str] = {}
    for trip in raw_trips:
        for s in trip["stops"]:
            n = s["name"]
            station_cities[n] = city_of(n) or "未知"
            if n in station_info:
                station_tele[n] = station_info[n]["telecode"]

    for c in ALL_CORRIDORS:
        for n in c["stations"]:
            station_lines[n].add(c["id"])
            station_cities.setdefault(n, city_of(n) or "未知")
            if n in station_info:
                station_tele.setdefault(n, station_info[n]["telecode"])

    def station_service_class(name: str) -> str:
        classes = {all_corridor_by_id[lid]["service_class"] for lid in station_lines[name]}
        if classes == {"bus_intercity"}:
            return "bus_intercity"
        if classes == {"ticket_12306"}:
            return "ticket_12306"
        if "bus_intercity" in classes and "ticket_12306" in classes:
            return "both"
        return "unknown"

    # 12306 reference coordinates (GCJ-02) for fallback / disambiguation.
    ref_12306: dict[str, tuple[float, float]] = {}
    for trip in raw_trips:
        for s in trip["stops"]:
            if s.get("lat") and s.get("lon") and s["name"] not in ref_12306:
                lat, lon = gcj02_to_wgs84(float(s["lat"]), float(s["lon"]))
                ref_12306[s["name"]] = (lat, lon)

    stations = []
    for name in sorted(station_lines):
        ref = ref_12306.get(name)
        node, candidates = pick_rail_coord(name, ref, osm_nodes)
        if node is not None:
            lat, lon = float(node["lat"]), float(node["lon"])
            source = f"OSM node {node['id']}"
            osm_id = node["id"]
        elif ref is not None:
            lat, lon = ref
            source = "12306 (GCJ-02 converted to WGS-84)"
            osm_id = None
        else:
            raise RuntimeError(f"no coordinate for intercity station {name}")
        g_lat, g_lon = wgs84_to_gcj02(lat, lon)
        stations.append(
            {
                "id": f"rail:{name}",
                "name": name,
                "city": station_cities.get(name, "未知"),
                "kind": "intercity",
                "network": "intercity",
                "in_scope": True,
                "service_class": station_service_class(name),
                "service_class_label": SERVICE_CLASS_LABELS.get(station_service_class(name), "未知"),
                "lines": "|".join(sorted(all_corridor_by_id[x]["name"] for x in station_lines[name])),
                "line_ids": sorted(station_lines[name]),
                "lat_wgs84": round(lat, 6),
                "lon_wgs84": round(lon, 6),
                "lat_gcj02": round(g_lat, 6),
                "lon_gcj02": round(g_lon, 6),
                "telecode": station_tele.get(name, ""),
                "source": source,
                "osm_id": osm_id,
                "note": "",
            }
        )

    # Convert trip stops to the final shape and drop out-of-scope stops.
    trips_out = []
    for trip in raw_trips:
        stops_out = []
        for i, s in enumerate(trip["stops"], 1):
            stops_out.append(
                {
                    "seq": i,
                    "station_id": f"rail:{s['name']}",
                    "station_name": s["name"],
                    "arr": s["arr"],
                    "dep": s["dep"],
                }
            )
        trips_out.append(
            {
                "train_code": trip["train_code"],
                "line_ids": trip["line_ids"],
                "service_class": trip["service_class"],
                "stops": stops_out,
            }
        )
    trips_out.sort(key=lambda t: (t["stops"][0]["dep"] if t["stops"][0]["dep"] is not None else 0, t["train_code"]))
    return stations, trips_out


def prefix_is_cs(td: dict, names: list[str]) -> bool:
    code = str(td.get("stationTrainCodeAll") or td.get("trainCode") or "")
    return code[:1] in {"C", "S"}


# ---------------------------------------------------------------------------
# Metro
# ---------------------------------------------------------------------------
def build_hk_mtr():
    """Load the static Hong Kong MTR network and build metro line/station rows.

    MTR does not publish per-train timetables for urban lines; this uses the
    same first/last + headway frequency model as the mainland metro.  The
    station order and coordinates are derived from OpenStreetMap MTR route
    relations and stored in ``data/raw/hk_mtr.json``.
    """
    data = json.loads(HK_MTR.read_text(encoding="utf-8"))
    station_meta = {s["name"]: s for s in data["stations"]}
    line_names: dict[str, set[str]] = defaultdict(set)
    line_ids: dict[str, set[str]] = defaultdict(set)
    lines = []
    for raw_line in data["lines"]:
        patterns = []
        for p in raw_line["patterns"]:
            names = p["station_names"]
            for name in names:
                line_names[name].add(raw_line["name"])
                line_ids[name].add(raw_line["id"])
            patterns.append(
                {
                    "id": p["id"],
                    "direction": p["direction"],
                    "loop": None,
                    "stop_ids": [f"metro:香港:{name}" for name in names],
                    "station_names": names,
                    "distances_km": [None] * (len(names) - 1),
                }
            )
        lines.append(
            {
                "id": raw_line["id"],
                "name": raw_line["name"],
                "city": "香港",
                "mode": "metro",
                "color": raw_line["color"],
                "max_speed_kmh": raw_line["max_speed_kmh"],
                "avg_speed_kmh": raw_line["avg_speed_kmh"],
                "service_start": raw_line["service_start"],
                "service_end": raw_line["service_end"],
                "headway_peak_min": raw_line["headway_peak_min"],
                "headway_offpeak_min": raw_line["headway_offpeak_min"],
                "patterns": patterns,
            }
        )
    stations = []
    for name in sorted(line_names):
        meta = station_meta[name]
        lat, lon = float(meta["lat"]), float(meta["lon"])
        g_lat, g_lon = wgs84_to_gcj02(lat, lon)
        stations.append(
            {
                "id": f"metro:香港:{name}",
                "name": name,
                "city": "香港",
                "kind": "metro",
                "network": "hk_mtr",
                "in_scope": True,
                "service_class": "metro",
                "service_class_label": "地铁",
                "lines": "|".join(sorted(line_names[name])),
                "line_ids": sorted(line_ids[name]),
                "lat_wgs84": round(lat, 6),
                "lon_wgs84": round(lon, 6),
                "lat_gcj02": round(g_lat, 6),
                "lon_gcj02": round(g_lon, 6),
                "telecode": "",
                "source": "OpenStreetMap MTR route relations (WGS-84, station coordinates averaged)",
                "osm_id": None,
                "note": "MTR frequency model; first/last/headway approximations",
            }
        )
    return stations, lines


def build_metro(station_info: dict[str, dict], osm_nodes: list[dict]):
    gz_csv = load_metro_csv(METRO_SRC / "GUANGZHOU.csv")
    sz_csv = load_metro_csv(METRO_SRC / "SHENZHEN.csv")
    gz_by_name = {row["name"]: row for row in gz_csv.values()}
    sz_by_name = {row["name"]: row for row in sz_csv.values()}
    gz_model = parse_metro_model(METRO_SRC / "广州地铁.m")
    sz_model = parse_metro_model(METRO_SRC / "深圳地铁.m")
    gz_open = parse_open_time(METRO_SRC / "广州地铁.m")
    sz_open = parse_open_time(METRO_SRC / "深圳地铁.m")

    metro_stations: dict[str, dict] = {}
    lines_out: list[dict] = []

    def add_or_get_station(station_city: str, name: str, csv_row: dict | None, source: str, line_name: str) -> dict:
        key = f"metro:{station_city}:{name}"
        if key not in metro_stations:
            if csv_row is None:
                raise RuntimeError(f"no metro coordinate for {station_city} {name}")
            lat, lon = csv_row["lat"], csv_row["lon"]
            g_lat, g_lon = wgs84_to_gcj02(lat, lon)
            metro_stations[key] = {
                "id": key,
                "name": name,
                "city": station_city,
                "kind": "metro",
                "network": {"广州": "guangzhou_metro", "深圳": "shenzhen_metro", "东莞": "dongguan_metro", "佛山": "guangzhou_metro"}[station_city],
                "in_scope": station_city in CITIES,
                "service_class": "metro",
                "service_class_label": "地铁",
                "lines": set(),
                "line_ids": set(),
                "lat_wgs84": round(lat, 6),
                "lon_wgs84": round(lon, 6),
                "lat_gcj02": round(g_lat, 6),
                "lon_gcj02": round(g_lon, 6),
                "telecode": "",
                "source": source,
                "osm_id": None,
                "note": "",
            }
        metro_stations[key]["lines"].add(line_name)
        return metro_stations[key]

    def filter_and_patch_pattern(city: str, line_id: str, line_name: str, stops: list[str], by_name: dict, special_trim: dict | None = None):
        stops = list(stops)
        if special_trim:
            # e.g. G14: cut off at the last operational station.
            if special_trim.get("truncate_after") in stops:
                idx = stops.index(special_trim["truncate_after"])
                stops = stops[: idx + 1]
        # Keep stations for which the MetroEditor data has coordinates.
        return [s for s in stops if s in by_name]

    for city, model, keep, by_name in [
        ("广州", gz_model, GZ_KEEP, gz_by_name),
        ("深圳", sz_model, SZ_KEEP, sz_by_name),
    ]:
        for lid, info in model.items():
            if keep is not None and lid not in keep:
                continue
            if not info["name"]:
                continue
            city_short = "gz" if city == "广州" else "sz"
            display_name = f"{city}地铁{info['name']}"
            if lid == "GF":
                display_name = "广佛线"
            if lid == "APM":
                display_name = "广州地铁APM线"
            if city == "深圳" and lid == "SZ2_8":
                display_name = "深圳地铁2号线/8号线"
            if city == "深圳" and lid == "SZ6_Z":
                display_name = "深圳地铁6号线支线"
            open_map = gz_open if city == "广州" else sz_open
            service_start, service_end = open_map.get(lid, open_map.get("GLOBAL", DEFAULT_SERVICE))
            peak_hw, off_hw = METRO_HEADWAYS.get(lid, (6.0, 8.0))
            line_out = {
                "id": f"{city_short}:{lid}",
                "name": display_name,
                "city": city,
                "mode": "metro",
                "color": info.get("color") or "#888888",
                "max_speed_kmh": info.get("maxspeed"),
                "avg_speed_kmh": METRO_AVG_SPEED_KMH.get(lid, 36),
                "service_start": service_start,
                "service_end": service_end,
                "headway_peak_min": peak_hw,
                "headway_offpeak_min": off_hw,
                "patterns": [],
            }
            for d in info["dirs"]:
                if d["future"]:
                    continue
                trim = None
                if lid == "G14" and d["id"] == "G14_2":
                    trim = {"truncate_after": "乐嘉路"}
                if lid == "G4":
                    # 官桥 is expected to open at the very end of 2026, not on
                    # the 2026-12-22 effective date used for the first build.
                    pass
                original_stops = d["stops"]
                kept = filter_and_patch_pattern(city, lid, display_name, original_stops, by_name, trim)
                # Explicitly drop not-yet-open stations from the effective
                # network.  The two cases known at 2026-12-21:
                if lid == "G4" and "官桥" in kept:
                    kept = [s for s in kept if s != "官桥"]
                if len(kept) < 2:
                    continue
                segment_distances = pattern_distances(original_stops, d["dist"], bool(d["loop"]), kept)
                stop_ids = []
                for s in kept:
                    row = by_name[s]
                    station_city = city
                    if city == "广州":
                        station_city = "佛山" if s in GZ_FOSHAN_BY_LINE.get(lid, set()) else "广州"
                    st = add_or_get_station(station_city, s, row, f"MetroEditor 2026-06-30 / {city}地铁站点表", display_name)
                    st["line_ids"].add(line_out["id"])
                    stop_ids.append(st["id"])
                line_out["patterns"].append(
                    {
                        "id": d["id"],
                        "direction": f"{kept[0]} → {kept[-1]}",
                        "loop": d["loop"],
                        "stop_ids": stop_ids,
                        "station_names": kept,
                        "distances_km": segment_distances,
                    }
                )
            if line_out["patterns"]:
                lines_out.append(line_out)

    # Dongguan: coordinates from OSM station nodes, line order from the
    # official 1/2 line station lists.  Hongfulu has no station=subway node;
    # its platform centre is used.
    dg_nodes = {}
    for n in osm_nodes:
        t = n.get("tags", {})
        if t.get("network") == "东莞轨道交通" and t.get("railway") == "station":
            dg_nodes.setdefault(t.get("name"), n)
    fallback_dg = {"鸿福路": (23.0119, 113.7530)}
    for line in DG_LINES:
        peak_hw, off_hw = METRO_HEADWAYS.get(line["id"], (6.0, 8.0))
        line_out = {
            "id": f"dg:{line['id']}",
            "name": f"东莞轨道交通{line['name']}",
            "city": "东莞",
            "mode": "metro",
            "color": line["color"],
            "max_speed_kmh": line["maxspeed"],
            "avg_speed_kmh": METRO_AVG_SPEED_KMH.get(line["id"], 40),
            "service_start": DEFAULT_DG_SERVICE[0],
            "service_end": DEFAULT_DG_SERVICE[1],
            "headway_peak_min": peak_hw,
            "headway_offpeak_min": off_hw,
            "patterns": [],
        }
        stop_ids = []
        for s in line["stations"]:
            if s in dg_nodes:
                lat, lon = float(dg_nodes[s]["lat"]), float(dg_nodes[s]["lon"])
                source = f"OSM node {dg_nodes[s]['id']}"
                osm_id = dg_nodes[s]["id"]
            elif s in fallback_dg:
                lat, lon = fallback_dg[s]
                source = "OSM platform nodes (centre)"
                osm_id = None
            else:
                raise RuntimeError(f"no coordinate for Dongguan metro station {s}")
            g_lat, g_lon = wgs84_to_gcj02(lat, lon)
            key = f"metro:{DG_METRO_CITY}:{s}"
            if key not in metro_stations:
                metro_stations[key] = {
                    "id": key,
                    "name": s,
                    "city": DG_METRO_CITY,
                    "kind": "metro",
                    "network": "dongguan_metro",
                    "in_scope": True,
                    "service_class": "metro",
                    "service_class_label": "地铁",
                    "lines": set(),
                    "line_ids": set(),
                    "lat_wgs84": round(lat, 6),
                    "lon_wgs84": round(lon, 6),
                    "lat_gcj02": round(g_lat, 6),
                    "lon_gcj02": round(g_lon, 6),
                    "telecode": "",
                    "source": source,
                    "osm_id": osm_id,
                    "note": "",
                }
            metro_stations[key]["lines"].add(line_out["name"])
            metro_stations[key]["line_ids"].add(line_out["id"])
            stop_ids.append(key)
        line_out["patterns"].append(
            {
                "id": f"DG{line['id']}_0",
                "direction": f"{line['stations'][0]} → {line['stations'][-1]}",
                "loop": None,
                "stop_ids": stop_ids,
                "station_names": line["stations"],
                "distances_km": [None] * (len(line["stations"]) - 1),
            }
        )
        lines_out.append(line_out)

    # Final metro station rows.
    stations_out = []
    for st in metro_stations.values():
        st = dict(st)
        st["lines"] = "|".join(sorted(st["lines"]))
        st["line_ids"] = sorted(st["line_ids"])
        stations_out.append(st)
    stations_out.sort(key=lambda x: (x["city"], x["name"]))
    lines_out.sort(key=lambda x: (x["city"], x["id"]))
    return stations_out, lines_out


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", default=DATE)
    args = parser.parse_args()
    if not re.fullmatch(r"\d{8}", args.date):
        parser.error("--date must be YYYYMMDD")
    effective_date = f"{args.date[:4]}-{args.date[4:6]}-{args.date[6:]}"
    weekday = "周" + "一二三四五六日"[dt.date(int(args.date[:4]), int(args.date[4:6]), int(args.date[6:])).weekday()]
    PROCESSED.mkdir(parents=True, exist_ok=True)
    station_info = load_station_info()
    osm_nodes = load_osm_nodes(
        [
            RAW / "osm_gz_rail_nodes.json",
            RAW / "osm_dg_rail_nodes.json",
            RAW / "osm_sz_rail_nodes.json",
            RAW / "osm_fs_rail_nodes.json",
            RAW / "osm_zq_rail_nodes.json",
            RAW / "osm_hz_rail_nodes.json",
            RAW / "osm_qy_rail_nodes.json",
            RAW / "osm_dg_subway_nodes.json",
        ]
    )
    rail_stations, trips = build_intercity(station_info, osm_nodes, args.date)
    metro_stations, metro_lines = build_metro(station_info, osm_nodes)
    hk_mtr_stations, hk_mtr_lines = build_hk_mtr()
    metro_stations.extend(hk_mtr_stations)
    metro_lines.extend(hk_mtr_lines)

    # Attach transfer links after both sides exist.
    metro_ids = {s["id"] for s in metro_stations}
    transfers = []
    for rail in rail_stations:
        for link in RAIL_TO_METRO.get(rail["name"], []):
            city, metro_name = link[0], link[1]
            transfer_type = link[2] if len(link) > 2 else "in_station"
            mid = f"metro:{city}:{metro_name}"
            if mid in metro_ids:
                default_minutes = 10 if transfer_type == "out_of_station" else 5
                transfers.append(
                    {
                        "from": rail["id"],
                        "to": mid,
                        "type": "rail-metro",
                        "transfer_type": transfer_type,
                        "minutes": default_minutes,
                        "note": (
                            "出站换乘，按默认 10 分钟估算"
                            if transfer_type == "out_of_station"
                            else "站内换乘，按默认 5 分钟估算"
                        ),
                    }
                )

    # Cross-border links.  MTR does not treat the border stations as normal
    # interchanges; the user-facing model recommends boarding/alighting at
    # Sheung Shui and folding the Lo Wu/Lok Ma Chau shuttle into the border
    # crossing.  Both directions use the same edge.
    for a, b, note in [
        (
            "metro:深圳:罗湖",
            "metro:香港:上水",
            "罗湖口岸跨境换乘，含罗湖↔上水东铁接驳与候车，按 30 分钟估算",
        ),
        (
            "metro:深圳:福田口岸",
            "metro:香港:上水",
            "福田口岸跨境换乘，含落马洲↔上水东铁接驳与候车，按 30 分钟估算",
        ),
    ]:
        transfers.append(
            {
                "from": a,
                "to": b,
                "type": "border",
                "transfer_type": "border",
                "minutes": 30,
                "note": note,
            }
        )

    # Paid-area / walkway links between separately named MTR stations.
    for a, b, transfer_type, minutes, note in [
        ("metro:香港:中环", "metro:香港:香港", "in_station", 5, "中环—香港站步行连接，按默认站内换乘 5 分钟估算"),
        ("metro:香港:尖沙咀", "metro:香港:尖东", "in_station", 5, "尖沙咀—尖东站步行连接，按默认站内换乘 5 分钟估算"),
        ("metro:香港:旺角", "metro:香港:旺角东", "out_of_station", 10, "旺角—旺角东站步行连接，按默认站外换乘 10 分钟估算"),
    ]:
        if a in metro_ids and b in metro_ids:
            transfers.append(
                {
                    "from": a,
                    "to": b,
                    "type": "walk",
                    "transfer_type": transfer_type,
                    "minutes": minutes,
                    "note": note,
                }
            )

    # Cross-city metro shuttle: 莞深畅行接驳线（莞747路区间线）between
    # Dongguan Metro Line 1 梅塘 and Shenzhen Metro Line 6 Branch 深理工.
    # 4.2 km; a 10-minute ride plus walking; the user-facing model uses 20 min.
    if "metro:东莞:梅塘" in metro_ids and "metro:深圳:深理工" in metro_ids:
        transfers.append(
            {
                "from": "metro:东莞:梅塘",
                "to": "metro:深圳:深理工",
                "type": "shuttle",
                "transfer_type": "shuttle",
                "minutes": 20,
                "note": "莞深畅行接驳线（莞747路区间线）：梅塘↔深理工，按 20 分钟估算（含步行；不含候车）",
            }
        )

    # Two nearby rail stations often share the same metro interchange but are
    # distinct rail stations (广州南/番禺, 广州新塘/新塘南, 花都/广州北,
    # 虎门/虎门北).  Add a direct rail-rail walking link so the planner does
    # not have to "ride" the metro just to cross between them.  These are
    # out-of-station transfers by default; transfer_times.csv can override.
    metro_to_rails: dict[str, list[str]] = defaultdict(list)
    for tr in transfers:
        if tr["type"] == "rail-metro":
            metro_to_rails[tr["to"]].append(tr["from"])
    existing_pairs = {(tr["from"], tr["to"]) for tr in transfers}
    for rails in metro_to_rails.values():
        rails = sorted(set(rails))
        for i in range(len(rails)):
            for j in range(i + 1, len(rails)):
                a, b = rails[i], rails[j]
                if (a, b) in existing_pairs or (b, a) in existing_pairs:
                    continue
                transfers.append(
                    {
                        "from": a,
                        "to": b,
                        "type": "rail-rail",
                        "transfer_type": "out_of_station",
                        "minutes": 10,
                        "note": "相邻铁路站通过共同地铁枢纽连接，按默认站外换乘 10 分钟估算",
                    }
                )
                existing_pairs.add((a, b))

    all_stations = rail_stations + metro_stations
    all_stations.sort(key=lambda s: ({"intercity": 0, "metro": 1}.get(s["kind"], 9), s["city"], s["name"]))
    for s in all_stations:
        s["city"] = s["city"]

    columns = [
        "id", "name", "city", "kind", "network", "in_scope", "service_class", "service_class_label", "lines", "lat_wgs84", "lon_wgs84",
        "lat_gcj02", "lon_gcj02", "telecode", "source", "osm_id", "note",
    ]
    with (PROCESSED / "stations.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=columns)
        w.writeheader()
        for s in all_stations:
            w.writerow({k: s.get(k, "") for k in columns})

    (PROCESSED / "stations.json").write_text(
        json.dumps(all_stations, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (PROCESSED / "intercity_lines.json").write_text(
        json.dumps(ALL_CORRIDORS, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (PROCESSED / "intercity_trips.json").write_text(
        json.dumps(trips, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (PROCESSED / "metro_lines.json").write_text(
        json.dumps(metro_lines, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (PROCESSED / "transfers.json").write_text(
        json.dumps(transfers, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (PROCESSED / "network.json").write_text(
        json.dumps(
            {
                "meta": {
                    "effective_date": effective_date,
                    "generated_from": {
                        "timetable": f"12306 mini-program API, {effective_date} {weekday}",
                        "rail_coordinates": "OpenStreetMap WGS-84",
                        "bus_intercity": "Guangdong Intercity six-line network, complete including Foshan/Huizhou/Zhaoqing/Qingyuan",
                        "ticket_12306": "C/S services at 12306-only lines, kept to the Guangzhou-Dongguan-Shenzhen focus",
                        "metro": "MetroEditor example data 2026-06-30 (Apache-2.0), currently operational sections; Guangzhou Metro lines include their Foshan tails",
                        "dongguan_metro": "OSM station nodes + official station lists",
                        "hk_mtr": "OpenStreetMap MTR route relations; MTR first/last/headway frequency model (no full urban timetable published)",
                    },
                    "coordinate_systems": ["WGS-84", "GCJ-02"],
                },
                "stations": all_stations,
                "intercity_lines": ALL_CORRIDORS,
                "metro_lines": metro_lines,
                "transfers": transfers,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    summary = {
        "effective_date": effective_date,
        "intercity_stations": len(rail_stations),
        "metro_stations": len(metro_stations),
        "intercity_lines": len(ALL_CORRIDORS),
        "metro_lines": len(metro_lines),
        "metro_patterns": sum(len(x["patterns"]) for x in metro_lines),
        "intercity_trips": len(trips),
        "intercity_trips_by_service_class": dict(Counter(t["service_class"] for t in trips)),
        "intercity_trips_by_line": dict(
            Counter(lid for t in trips for lid in t["line_ids"])
        ),
        "transfers": len(transfers),
        "stations_by_city": dict(Counter(s["city"] for s in all_stations)),
        "rail_stations_by_service_class": dict(Counter(s["service_class"] for s in rail_stations)),
        "rail_station_counts_by_city": dict(Counter(s["city"] for s in rail_stations)),
        "rail_stations": [s["name"] for s in rail_stations],
        "metro_station_count_by_city": dict(Counter(s["city"] for s in metro_stations)),
    }
    (PROCESSED / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps({k: v for k, v in summary.items() if k not in {"rail_stations"}}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
