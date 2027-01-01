"""Daily timetable data checks that do not depend on specific train codes."""
from __future__ import annotations

import re
import unittest

from railwaytimetable.router import JourneyRouter
from scripts.build_network import normalise_stop


class DailyDataQualityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.router = JourneyRouter()

    def test_overnight_stop_arrival_is_previous_day(self):
        # C2101: 常平 arr 23:59, dep 00:01 next day.  dayDifference is the
        # departure date, so arrival must not become 47:59.
        stop = normalise_stop(
            {"stationName": "常平", "arriveTime": "2359", "startTime": "0001", "dayDifference": "1"}
        )
        self.assertEqual(stop["arr"], 23 * 60 + 59)
        self.assertEqual(stop["dep"], 24 * 60 + 1)
        final = normalise_stop(
            {"stationName": "深圳", "arriveTime": "0027", "startTime": "0027", "dayDifference": "1"}
        )
        self.assertEqual(final["arr"], 24 * 60 + 27)
        self.assertEqual(final["dep"], 24 * 60 + 27)

    def test_metadata_and_trip_structure(self):
        network = self.router.network
        self.assertRegex(network["meta"]["effective_date"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertGreaterEqual(len(self.router.trips), 400)
        self.assertGreaterEqual(len(self.router.stations), 800)
        station_ids = set(self.router.stations)
        seen_codes = set()
        for trip in self.router.trips:
            code = trip["train_code"]
            self.assertNotIn(code, seen_codes, f"duplicate train code {code}")
            seen_codes.add(code)
            self.assertRegex(code, r"^[CSGDT]\d")
            self.assertIn(trip["service_class"], {"bus_intercity", "ticket_12306"})
            stops = trip["stops"]
            self.assertGreaterEqual(len(stops), 2)
            for index, stop in enumerate(stops):
                self.assertIn(stop["station_id"], station_ids, f"{code}: unknown station {stop['station_id']}")
                self.assertEqual(stop["station_name"], self.router.stations[stop["station_id"]]["name"])
                self.assertLessEqual(stop["arr"], stop["dep"], f"{code}: arr after dep")
                if index:
                    self.assertLessEqual(stops[index - 1]["dep"], stop["arr"], f"{code}: non-monotonic times")
        self.assertGreater(len({t["service_class"] for t in self.router.trips}), 1)

    def test_transfer_links_reference_existing_stations(self):
        for tr in self.router.network.get("transfers", []):
            self.assertIn(tr["from"], self.router.stations)
            self.assertIn(tr["to"], self.router.stations)
            self.assertIn(tr.get("transfer_type", "in_station"), {"in_station", "out_of_station", "same_platform", "border", "shuttle"})

    def test_planner_returns_a_journey_for_live_data(self):
        # No specific train code is asserted: this is a smoke check that the
        # current timetable can still produce a complete journey.
        journey = self.router.plan("rail:广州东", "rail:深圳", "08:00")
        self.assertTrue(journey["legs"])
        self.assertEqual(journey["transfer_mode"], "walk")
        self.assertEqual(journey["departure_time"], "08:00")


if __name__ == "__main__":
    unittest.main()
