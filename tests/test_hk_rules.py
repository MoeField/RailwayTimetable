"""Deterministic tests for Hong Kong boarding and transfer rules.

These use a small synthetic network so they do not depend on whether a given
day happens to have a direct 08:30 or 09:00 West Kowloon train.
"""
from __future__ import annotations

import unittest

from railwaytimetable.router import JourneyRouter


def _station(station_id, name, city, kind, lat, lon):
    return {
        "id": station_id,
        "name": name,
        "city": city,
        "kind": kind,
        "network": "test",
        "in_scope": True,
        "service_class": "metro" if kind == "metro" else "ticket_12306",
        "service_class_label": "地铁" if kind == "metro" else "国铁",
        "lines": "",
        "line_ids": [],
        "lat_wgs84": lat,
        "lon_wgs84": lon,
        "lat_gcj02": lat,
        "lon_gcj02": lon,
    }


class HongKongRuleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        stations = [
            _station("rail:香港西九龙", "香港西九龙", "香港", "intercity", 22.3036, 114.1667),
            _station("rail:广州南", "广州南", "广州", "intercity", 22.9914, 113.2640),
            _station("rail:福田", "福田", "深圳", "intercity", 22.5413, 114.0512),
            _station("metro:香港:中环", "中环", "香港", "metro", 22.2820, 114.1580),
            _station("metro:香港:九龙", "九龙", "香港", "metro", 22.3040, 114.1610),
            _station("metro:深圳:福田", "福田", "深圳", "metro", 22.5413, 114.0512),
            _station("metro:深圳:市民中心", "市民中心", "深圳", "metro", 22.5430, 114.0630),
        ]
        intercity_lines = [
            {
                "id": "hk:test",
                "name": "测试香港直通",
                "service_class": "ticket_12306",
                "color": "#b91c1c",
                "hk_g": True,
                "stations": ["福田", "香港西九龙", "广州南"],
            }
        ]
        metro_lines = [
            {
                "id": "hk:test_mtr",
                "name": "测试港铁",
                "city": "香港",
                "mode": "metro",
                "color": "#007dc5",
                "max_speed_kmh": 80,
                "avg_speed_kmh": 36,
                "service_start": "06:00",
                "service_end": "23:00",
                "headway_peak_min": 5.0,
                "headway_offpeak_min": 5.0,
                "patterns": [
                    {
                        "id": "TM_0",
                        "direction": "中环 → 九龙",
                        "loop": None,
                        "stop_ids": ["metro:香港:中环", "metro:香港:九龙"],
                        "station_names": ["中环", "九龙"],
                        "distances_km": [None],
                    }
                ],
            },
            {
                "id": "sz:test_mtr",
                "name": "测试深圳地铁",
                "city": "深圳",
                "mode": "metro",
                "color": "#007dc5",
                "max_speed_kmh": 80,
                "avg_speed_kmh": 36,
                "service_start": "06:00",
                "service_end": "23:00",
                "headway_peak_min": 5.0,
                "headway_offpeak_min": 5.0,
                "patterns": [
                    {
                        "id": "SZ_0",
                        "direction": "市民中心 → 福田",
                        "loop": None,
                        "stop_ids": ["metro:深圳:市民中心", "metro:深圳:福田"],
                        "station_names": ["市民中心", "福田"],
                        "distances_km": [None],
                    }
                ],
            },
        ]
        transfers = [
            {
                "from": "rail:香港西九龙",
                "to": "metro:香港:九龙",
                "type": "rail-metro",
                "transfer_type": "out_of_station",
                "minutes": 10,
            },
            {
                "from": "rail:福田",
                "to": "metro:深圳:福田",
                "type": "rail-metro",
                "transfer_type": "in_station",
                "minutes": 5,
            },
        ]
        trips = [
            {
                "train_code": "G9001",
                "line_ids": ["hk:test"],
                "service_class": "ticket_12306",
                "stops": [
                    {"seq": 1, "station_id": "rail:福田", "station_name": "福田", "arr": 450, "dep": 450},
                    {"seq": 2, "station_id": "rail:香港西九龙", "station_name": "香港西九龙", "arr": 490, "dep": 490},
                    {"seq": 3, "station_id": "rail:广州南", "station_name": "广州南", "arr": 550, "dep": 550},
                ],
            },
            {
                "train_code": "G9002",
                "line_ids": ["hk:test"],
                "service_class": "ticket_12306",
                "stops": [
                    {"seq": 1, "station_id": "rail:香港西九龙", "station_name": "香港西九龙", "arr": 540, "dep": 540},
                    {"seq": 2, "station_id": "rail:广州南", "station_name": "广州南", "arr": 600, "dep": 600},
                ],
            },
            {
                "train_code": "G9003",
                "line_ids": ["hk:test"],
                "service_class": "ticket_12306",
                "stops": [
                    {"seq": 1, "station_id": "rail:广州南", "station_name": "广州南", "arr": 420, "dep": 420},
                    {"seq": 2, "station_id": "rail:香港西九龙", "station_name": "香港西九龙", "arr": 480, "dep": 480},
                ],
            },
        ]
        network = {
            "meta": {"effective_date": "2027-01-01"},
            "stations": stations,
            "intercity_lines": intercity_lines,
            "metro_lines": metro_lines,
            "transfers": transfers,
        }
        cls.router = JourneyRouter(network=network, trips=trips)

    def _rides(self, journey):
        return [leg for leg in journey["legs"] if leg["type"] == "ride"]

    def test_boarding_a_hk_train_has_45_minute_buffer(self):
        j = self.router.plan("rail:香港西九龙", "rail:广州南", "08:00")
        self.assertEqual(j["boarding_buffer_min"], 45)
        rides = self._rides(j)
        self.assertEqual(rides[0]["trip_code"], "G9002")
        self.assertEqual(rides[0]["depart"], "09:00")
        self.assertEqual(rides[0]["wait_min"], 60.0)
        self.assertEqual(rides[0]["arrive"], "10:00")

    def test_hsr_origin_to_mtr_has_no_boarding_buffer(self):
        # Starting at West Kowloon and walking to the MTR does not board a
        # cross-border train, so no 45-minute buffer is added.
        j = self.router.plan("rail:香港西九龙", "metro:香港:中环", "08:00")
        self.assertEqual(j["boarding_buffer_min"], 0)
        self.assertTrue(self._rides(j))
        walk = next(leg for leg in j["legs"] if leg["type"] == "walk")
        self.assertEqual(walk["transfer_type"], "out_of_station")
        self.assertEqual(walk["minutes"], 10.0)

    def test_g_arrival_to_mtr_uses_30_minute_transfer(self):
        # Arriving on G9003 at 08:00 and continuing by MTR is a 30-minute
        # cross-border transfer, not a boarding buffer.
        j = self.router.plan("rail:广州南", "metro:香港:中环", "07:00")
        self.assertEqual(j["boarding_buffer_min"], 0)
        self.assertEqual(self._rides(j)[0]["trip_code"], "G9003")
        walk = next(leg for leg in j["legs"] if leg["type"] == "walk")
        self.assertEqual(walk["transfer_type"], "hk_transfer")
        self.assertEqual(walk["minutes"], 30.0)

    def test_mtr_to_hsr_boards_with_45_minute_buffer(self):
        j = self.router.plan("metro:香港:中环", "rail:广州南", "07:40")
        self.assertEqual(j["boarding_buffer_min"], 45)
        g_rides = [leg for leg in self._rides(j) if leg["from"]["id"] == "rail:香港西九龙"]
        self.assertTrue(g_rides)
        self.assertGreaterEqual(g_rides[0]["wait_min"], 45)
        self.assertEqual(g_rides[0]["depart"], "09:00")

    def test_mainland_g_transfer_uses_30_minutes(self):
        j = self.router.plan("metro:深圳:市民中心", "rail:广州南", "06:00")
        self.assertEqual(j["boarding_buffer_min"], 0)
        transfer = next(leg for leg in j["legs"] if leg["type"] == "walk")
        self.assertEqual(transfer["transfer_type"], "hk_transfer")
        self.assertEqual(transfer["minutes"], 30.0)
        self.assertEqual(self._rides(j)[-1]["depart"], "07:30")


if __name__ == "__main__":
    unittest.main()
