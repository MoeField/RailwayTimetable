"""Tests for the timetable-derived intercity train positions."""
from __future__ import annotations

import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HARNESS = ROOT / "tests" / "js_train_positions_harness.js"


class TrainPositionTests(unittest.TestCase):
    def test_positions_from_timetable(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        proc = subprocess.run(
            [node, str(HARNESS)],
            input=json.dumps([180, 480, 510]),
            text=True,
            capture_output=True,
            cwd=str(ROOT),
            timeout=120,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr[-2000:])
        results = json.loads(proc.stdout)
        self.assertEqual(len(results), 3)
        self.assertEqual(results[0], [])
        self.assertGreater(len(results[1]), 0)
        self.assertGreater(len(results[2]), 0)

        for train in results[1]:
            self.assertIn(train["status"], {"moving", "dwelling", "arriving"})
            self.assertTrue(22.0 < train["lat"] < 24.5, train)
            self.assertTrue(112.0 < train["lon"] < 114.5, train)

        c8003 = next(train for train in results[2] if train["tripCode"] == "C8003")
        self.assertEqual(c8003["from"], "广州东")
        self.assertEqual(c8003["to"], "深圳")
        self.assertEqual(c8003["eta"], "08:57")
        self.assertAlmostEqual(c8003["progress"], 30 / 57, places=6)

    def test_connector_segment_uses_corridor_path(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        proc = subprocess.run(
            [node, str(HARNESS)],
            input=json.dumps([718]),
            text=True,
            capture_output=True,
            cwd=str(ROOT),
            timeout=120,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr[-2000:])
        positions = json.loads(proc.stdout)[0]
        s4834 = next(train for train in positions if train["tripCode"] == "S4834")
        self.assertEqual(s4834["from"], "虎门北")
        self.assertEqual(s4834["to"], "广州莲花山")
        self.assertEqual(s4834["lineName"], "穗深城际 → 广惠城际")

    def test_page_has_train_layer_and_opacity_in_map_controls(self):
        html = (ROOT / "web" / "map.html").read_text(encoding="utf-8")
        self.assertIn("train_positions.js", html)
        self.assertIn("列车位置（含香港直通）", html)
        self.assertIn("train-time", html)
        self.assertIn("basemap-opacity-control", html)
        self.assertIn('id="basemap-opacity" type="range" min="0" max="100" value="27"', html)
        self.assertIn('class="train-symbol', html)
        self.assertNotIn('<div class="basemap-control">', html)


if __name__ == "__main__":
    unittest.main()
