"""Live-data checks for direct Hong Kong West Kowloon services."""
from __future__ import annotations

import json
import shutil
import subprocess
import unittest
from collections import Counter
from pathlib import Path

from railwaytimetable.router import JourneyRouter, parse_hhmm
from railwaytimetable.transfer_times import default_minutes

ROOT = Path(__file__).resolve().parents[1]
HK_POSITION_HARNESS = ROOT / "tests" / "js_hk_train_positions_harness.js"


class HongKongServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.router = JourneyRouter()

    def test_direct_g_train_is_on_virtual_hk_line(self):
        trip = next((t for t in self.router.trips if t["train_code"] == "G6545"), None)
        if trip is None:
            self.skipTest("G6545 is not in the current service-day timetable")
        self.assertIn("ic:hk_g_guangzhoudong", trip["line_ids"])
        self.assertEqual(self.router.trip_segment_lines["G6545"], ["ic:hk_g_guangzhoudong"] * 7)
        self.assertEqual(self.router.line_meta["ic:hk_g_guangzhoudong"]["hk_g"], True)

    def test_direct_train_from_guangzhou_south(self):
        j = self.router.plan("rail:广州南", "rail:香港西九龙", "08:00")
        rides = [leg for leg in j["legs"] if leg["type"] == "ride"]
        self.assertEqual(len(rides), 1)
        self.assertEqual(j["transfers"], 0)
        self.assertEqual(rides[0]["service_class"], "ticket_12306")
        self.assertIn("香港西九龙", rides[0]["line_name"])
        self.assertEqual(rides[0]["to"]["name"], "香港西九龙")
        self.assertEqual(rides[0]["line_id"], "ic:hk_g_guangshengg")
        self.assertTrue(rides[0]["trip_code"].startswith(("G", "T")))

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
        self.assertEqual(
            self.router._hk_transfer_type(
                "rail:香港西九龙", "rail:香港西九龙", "ic:hk_g_guangshengg", "ic:hk_g_guangshengg"
            ),
            "hk_boarding",
        )

    def test_hk_train_positions_use_hk_virtual_line(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        proc = subprocess.run(
            [node, str(HK_POSITION_HARNESS)],
            input=json.dumps([480]),
            text=True,
            capture_output=True,
            cwd=str(ROOT),
            timeout=120,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr[-2000:])
        positions = json.loads(proc.stdout)[0]
        g388 = next((p for p in positions if p["tripCode"] == "G388"), None)
        if g388 is None:
            self.skipTest("G388 is not active at 08:00 on the current service day")
        self.assertEqual(g388["lineName"], "广深港高铁（香港西九龙）")
        self.assertEqual(g388["line_id"], "ic:hk_g_guangshengg")
        self.assertEqual(g388["from"], "深圳北")
        self.assertEqual(g388["to"], "广州南")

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
