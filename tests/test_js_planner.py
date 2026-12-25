"""Parity tests for the browser-side JavaScript planner.

The static GitHub Pages site runs ``web/planner.js`` in the visitor's browser.
These tests compare that implementation against the Python reference router on
a representative set of journeys.  Node is optional for Python-only setups, so
the parity tests skip cleanly when ``node`` is unavailable.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import unittest
from pathlib import Path

from railwaytimetable.router import JourneyRouter

ROOT = Path(__file__).resolve().parents[1]
HARNESS = ROOT / "tests" / "js_planner_harness.js"

CASES = [
    ("rail:广州东", "rail:深圳", "08:00", "walk"),
    ("rail:番禺", "rail:深圳机场", "08:00", "walk"),
    ("metro:广州:广州东站", "rail:深圳", "08:30", "walk"),
    ("metro:广州:赤沙", "metro:广州:龙潭", "10:00", "walk"),
    ("rail:广州白云", "rail:飞霞", "08:00", "walk"),
    ("rail:广州东", "rail:惠州北", "08:00", "walk"),
    ("metro:广州:琶洲", "rail:广州莲花山", "08:00", "walk"),
    ("rail:广州莲花山", "metro:广州:琶洲", "08:00", "walk"),
    ("metro:广州:琶洲", "rail:广州莲花山", "08:00", "run"),
    ("rail:广州长隆", "metro:广州:汉溪长隆", "08:00", "walk"),
    ("rail:广州长隆", "metro:广州:汉溪长隆", "08:00", "run"),
    ("rail:广州南", "rail:番禺", "08:00", "walk"),
    ("metro:广州:体育西路", "rail:深圳北", "08:00", "walk"),
    ("rail:广州东", "rail:深圳", "10:00", "walk", "arrive"),
    ("rail:广州南", "rail:香港西九龙", "08:00", "walk"),
    ("rail:香港西九龙", "rail:广州南", "08:30", "walk"),
    ("rail:广州北", "rail:香港西九龙", "08:00", "walk"),
    ("rail:广州东", "rail:香港西九龙", "08:20", "walk"),
    ("metro:深圳:罗湖", "metro:香港:中环", "08:00", "walk"),
    ("metro:深圳:福田口岸", "metro:香港:中环", "08:00", "walk"),
    ("rail:香港西九龙", "metro:香港:中环", "09:00", "walk"),
    ("metro:香港:上水", "rail:香港西九龙", "08:00", "walk"),
    ("rail:香港西九龙", "rail:广州南", "08:30", "walk"),
    ("metro:香港:中环", "rail:广州南", "09:00", "walk"),
    ("metro:香港:上水", "metro:香港:中环", "23:50", "walk"),
    ("metro:东莞:东莞西站", "metro:深圳:深理工", "08:00", "walk"),
]


def _normalise(journey: dict) -> dict:
    if "error" in journey:
        return {"error": journey["error"]}
    keys = ["arrival_time", "duration_min", "transfers", "transfer_mode", "departure_time", "service_date", "time_mode", "arrive_by", "boarding_buffer_min"]
    result = {key: journey.get(key) for key in keys}
    result["legs"] = []
    for leg in journey.get("legs", []):
        if leg["type"] == "ride":
            result["legs"].append(
                {key: leg.get(key) for key in ["type", "mode", "line_id", "service_class", "trip_code", "depart", "arrive", "wait_min", "stop_ids"]}
            )
        elif leg["type"] == "transfer":
            item = {key: leg.get(key) for key in ["type", "mode", "minutes", "from_line", "to_line", "transfer_type", "source", "note"]}
            item["station"] = leg["station"]["id"]
            result["legs"].append(item)
        else:
            item = {key: leg.get(key) for key in ["type", "mode", "minutes", "from_line", "to_line", "transfer_type", "source", "note"]}
            item["from"] = leg["from"]["id"]
            item["to"] = leg["to"]["id"]
            result["legs"].append(item)
    return result


class JavaScriptPlannerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.router = JourneyRouter()

    def test_python_and_javascript_results_match(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        proc = subprocess.run(
            [node, str(HARNESS)],
            input=json.dumps(CASES, ensure_ascii=False),
            text=True,
            capture_output=True,
            cwd=str(ROOT),
            timeout=120,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr[-2000:])
        js_results = json.loads(proc.stdout)
        self.assertEqual(len(js_results), len(CASES))
        for case, js_result in zip(CASES, js_results):
            try:
                if len(case) > 4 and case[4] == "arrive":
                    py_result = self.router.plan_arrive_by(case[0], case[1], case[2], transfer_mode=case[3])
                else:
                    py_result = self.router.plan(case[0], case[1], case[2], transfer_mode=case[3])
                py_result["service_date"] = self.router.network["meta"]["effective_date"]
            except LookupError as exc:
                py_result = {"error": str(exc)}
            self.assertEqual(_normalise(py_result), _normalise(js_result), case)

    def test_page_uses_browser_planner(self):
        html = (ROOT / "web" / "map.html").read_text(encoding="utf-8")
        self.assertIn('./planner.js', html)
        self.assertIn('./train_positions.js', html)
        self.assertIn('列车位置（含香港直通）', html)
        self.assertIn('./timetable.js', html)
        self.assertIn('./timetable.json', html)
        self.assertNotIn('./intercity_trips.json', html)
        self.assertIn('./transfer_times.csv', html)
        self.assertIn('./hk_calendar.json', html)
        self.assertIn('香港西九龙直通', html)
        self.assertIn('stationAliases', html)
        self.assertIn('广州站、广州白云、虎门北目前无直达', html)
        self.assertNotIn('/api/plan', html)
        self.assertNotIn('staticPages', html)

    def test_page_data_copies_are_current(self):
        self.assertTrue((ROOT / "web" / "timetable.json").exists(), "run scripts/build_map.py")
        self.assertFalse((ROOT / "web" / "intercity_trips.json").exists())
        self.assertEqual(
            (ROOT / "web" / "transfer_times.csv").read_bytes(),
            (ROOT / "data" / "transfer_times.csv").read_bytes(),
            "run scripts/build_map.py after changing transfer_times.csv",
        )
        self.assertTrue((ROOT / "web" / "hk_calendar.json").exists(), "run scripts/build_map.py")
        self.assertEqual(
            (ROOT / "web" / "hk_calendar.json").read_bytes(),
            (ROOT / "data" / "processed" / "hk_calendar.json").read_bytes(),
            "run scripts/build_map.py after updating hk_calendar.json",
        )


if __name__ == "__main__":
    unittest.main()
