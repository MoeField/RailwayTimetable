"""Live-data checks for direct Hong Kong West Kowloon services."""
from __future__ import annotations

import json
import shutil
import subprocess
import unittest
from collections import Counter
from pathlib import Path

from railwaytimetable.router import JourneyRouter, format_minutes, parse_hhmm
from railwaytimetable.transfer_times import default_minutes

ROOT = Path(__file__).resolve().parents[1]
HK_POSITION_HARNESS = ROOT / "tests" / "js_hk_train_positions_harness.js"


class HongKongServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.router = JourneyRouter()

    def test_direct_trains_are_on_virtual_hk_lines(self):
        hk_trips = [
            trip
            for trip in self.router.trips
            if trip["stops"]
            and trip["stops"][-1]["station_name"] == "香港西九龙"
            and any(self.router.line_meta.get(lid, {}).get("hk_g") for lid in trip["line_ids"])
        ]
        self.assertTrue(hk_trips, "no direct services to Hong Kong West Kowloon in the current timetable")
        for trip in hk_trips:
            seg_lines = self.router.trip_segment_lines[trip["train_code"]]
            self.assertTrue(seg_lines)
            for lid in seg_lines:
                self.assertTrue(self.router.line_meta.get(lid, {}).get("hk_g"), (trip["train_code"], lid))

    def test_direct_train_from_guangzhou_south(self):
        direct = [
            trip
            for trip in self.router.trips
            if trip["stops"]
            and any(stop["station_name"] == "广州南" for stop in trip["stops"])
            and trip["stops"][-1]["station_name"] == "香港西九龙"
            and any(self.router.line_meta.get(lid, {}).get("hk_g") for lid in trip["line_ids"])
        ]
        self.assertTrue(direct, "no direct 广州南 → 香港西九龙 service in the current timetable")
        first_ride = min(
            (stop["dep"] for trip in direct for stop in trip["stops"] if stop["station_name"] == "广州南" and stop["dep"] is not None),
            default=None,
        )
        start = format_minutes(first_ride) if first_ride is not None else "08:00"
        j = self.router.plan("rail:广州南", "rail:香港西九龙", start)
        rides = [leg for leg in j["legs"] if leg["type"] == "ride"]
        self.assertTrue(rides)
        self.assertEqual(rides[-1]["to"]["name"], "香港西九龙")
        self.assertEqual(rides[-1]["service_class"], "ticket_12306")
        self.assertTrue(any(self.router.line_meta.get(leg["line_id"], {}).get("hk_g") for leg in rides))
        self.assertTrue(rides[-1]["trip_code"].startswith(("G", "T")))

    def test_boarding_at_hong_kong_west_kowloon_has_45_minute_buffer(self):
        start = "08:30"
        j = self.router.plan("rail:香港西九龙", "rail:广州南", start)
        self.assertEqual(j["boarding_buffer_min"], 45)
        rides = [leg for leg in j["legs"] if leg["type"] == "ride"]
        self.assertTrue(rides)
        self.assertGreaterEqual(parse_hhmm(rides[0]["depart"]), parse_hhmm(start) + 45)

    def test_transfer_involving_hk_service_uses_30_minutes(self):
        # No early direct train leaves 广州北, so this journey must transfer
        # onto a cross-border through service.
        j = self.router.plan("rail:广州北", "rail:香港西九龙", "08:00")
        hk_legs = [
            leg
            for leg in j["legs"]
            if leg.get("transfer_type") in {"hk_transfer", "hk_boarding"} and leg.get("minutes") == 30
        ]
        self.assertTrue(hk_legs, [leg.get("transfer_type") for leg in j["legs"]])
        ride_lines = [leg["line_id"] for leg in j["legs"] if leg["type"] == "ride"]
        self.assertTrue(any(self.router.line_meta.get(lid, {}).get("hk_g") for lid in ride_lines))

    def test_hk_transfer_defaults(self):
        self.assertEqual(default_minutes("hk_transfer", False, False, "walk"), 30.0)
        self.assertEqual(default_minutes("hk_transfer", False, False, "run"), 30.0)
        self.assertEqual(default_minutes("hk_boarding", False, False, "walk"), 45.0)
        self.assertEqual(default_minutes("hk_boarding", False, False, "run"), 45.0)
        self.assertEqual(
            self.router._hk_transfer_type(
                "rail:广州南", "rail:广州南", "ic:hk_g_guangshengg", "ic:guangshengg"
            ),
            "hk_transfer",
        )
        # Boarding a G train at West Kowloon is now a ride-edge 45-minute
        # buffer, not a transfer penalty; arriving/leaving HSR is normal.
        self.assertEqual(
            self.router._hk_transfer_type(
                "rail:香港西九龙", "rail:香港西九龙", "ic:hk_g_guangshengg", "ic:hk_g_guangshengg"
            ),
            "in_station",
        )
        self.assertEqual(
            self.router._hk_transfer_type(
                "metro:香港:柯士甸", "rail:香港西九龙", "hk:tml", "ic:hk_g_guangshengg"
            ),
            "in_station",
        )
        self.assertEqual(
            self.router._hk_transfer_type(
                "rail:香港西九龙", "metro:香港:九龙", "ic:hk_g_guangshengg", "hk:tcl"
            ),
            "hk_transfer",
        )
        self.assertEqual(default_minutes("border", False, False, "walk"), 30.0)
        self.assertEqual(default_minutes("border", False, False, "run"), 30.0)

    def test_border_crossings_fold_into_sheung_shui(self):
        for origin in ("metro:深圳:罗湖", "metro:深圳:福田口岸"):
            with self.subTest(origin=origin):
                j = self.router.plan(origin, "metro:香港:中环", "08:00")
                borders = [leg for leg in j["legs"] if leg.get("transfer_type") == "border"]
                self.assertEqual(len(borders), 1)
                self.assertEqual(borders[0]["minutes"], 30)
                self.assertEqual(borders[0]["from"]["name"], origin.split(":")[-1])
                self.assertEqual(borders[0]["to"]["name"], "上水")
                rides = [leg for leg in j["legs"] if leg["type"] == "ride"]
                self.assertEqual(rides[0]["from"]["name"], "上水")
                self.assertEqual(rides[0]["line_name"], "港铁东铁线")
                self.assertGreater(rides[0]["wait_min"], 0)

    def test_hsr_to_mtr_has_no_boarding_buffer_and_mtr_to_hsr_does(self):
        hk_to_mtr = self.router.plan("rail:香港西九龙", "metro:香港:中环", "09:00")
        self.assertEqual(hk_to_mtr["boarding_buffer_min"], 0)
        first_ride = next(leg for leg in hk_to_mtr["legs"] if leg["type"] == "ride")
        self.assertNotIn("香港西九龙", first_ride["line_name"])
        self.assertLess(hk_to_mtr["duration_min"], 40)

        mtr_to_hk = self.router.plan("metro:香港:中环", "rail:广州南", "09:00")
        self.assertEqual(mtr_to_hk["boarding_buffer_min"], 45)
        g_rides = [leg for leg in mtr_to_hk["legs"] if leg["type"] == "ride" and "香港西九龙" in leg["line_name"]]
        self.assertTrue(g_rides)
        self.assertGreaterEqual(g_rides[0]["wait_min"], 45)

    def test_mtr_late_night_service_crosses_midnight(self):
        j = self.router.plan("metro:香港:上水", "metro:香港:中环", "23:50")
        self.assertIn("+1天", j["arrival_time"])
        self.assertTrue(any(leg["line_name"] == "港铁东铁线" for leg in j["legs"] if leg["type"] == "ride"))

    def test_hk_train_positions_use_hk_virtual_line(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        proc = subprocess.run(
            [node, str(HK_POSITION_HARNESS)],
            input=json.dumps([480, 720, 900]),
            text=True,
            capture_output=True,
            cwd=str(ROOT),
            timeout=120,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr[-2000:])
        results = json.loads(proc.stdout)
        hk = [
            position
            for positions in results
            for position in positions
            if position["line_id"].startswith("ic:hk_g_")
        ]
        self.assertTrue(hk, "no Hong Kong through-train position found at 08:00/12:00/15:00")
        for position in hk:
            self.assertIn("香港西九龙", position["lineName"])
            self.assertTrue(position["tripCode"].startswith(("G", "T")))

    def test_direct_stations_include_dongguan_humen_and_guangzhou(self):
        calendar = json.loads((ROOT / "data" / "processed" / "hk_calendar.json").read_text(encoding="utf-8"))
        stations = {station["name"] for station in calendar["stations"]}
        for name in ("东莞", "虎门", "广州北", "广州东", "广州南", "广州新塘", "南沙北"):
            self.assertIn(name, stations)
        # 广州站 / 广州白云 / 虎门北 have no direct G/T service to West Kowloon.
        for name in ("广州站", "广州白云", "虎门北"):
            self.assertNotIn(name, stations)
        direct_guangzhou = {
            trip["train_code"]
            for trip in self.router.trips
            if trip["stops"]
            and trip["stops"][-1]["station_name"] == "香港西九龙"
            and any(stop["station_name"] in {"广州", "广州东", "广州南", "广州北", "广州新塘", "南沙北"} for stop in trip["stops"])
        }
        self.assertTrue(direct_guangzhou)

    def test_calendar_has_multi_day_direct_services(self):
        calendar = json.loads((ROOT / "data" / "processed" / "hk_calendar.json").read_text(encoding="utf-8"))
        self.assertEqual(len(calendar["window"]), 14)
        self.assertEqual(calendar["destination"], "香港西九龙")
        self.assertEqual(len(calendar["stations"]), 13)
        window = set(calendar["window"])
        rows = sum(len(station["trains"]) for station in calendar["stations"])
        self.assertGreater(rows, 300)
        codes = set()
        for station in calendar["stations"]:
            self.assertTrue(station["trains"])
            for train in station["trains"]:
                codes.add(train["train_code"])
                self.assertTrue(set(train["dates"]).issubset(window))
                self.assertLessEqual(train["depart"], train["arrive"])
        self.assertGreater(len(codes), 150)
        # The window crosses the late-December timetable change, where many
        # cross-border through services are numbered T rather than G.
        prefixes = Counter(code[:1] for code in codes)
        self.assertGreaterEqual(prefixes["G"], 50)
        self.assertGreaterEqual(prefixes["T"], 20)


if __name__ == "__main__":
    unittest.main()
