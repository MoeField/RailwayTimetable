import json
import tempfile
import unittest
from pathlib import Path

from railwaytimetable.router import JourneyRouter, parse_hhmm

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = ROOT / "tests" / "fixtures" / "snapshot"


class RouterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        network = json.loads((SNAPSHOT / "network.json").read_text(encoding="utf-8"))
        trips = json.loads((SNAPSHOT / "intercity_trips.json").read_text(encoding="utf-8"))
        cls.router = JourneyRouter(network=network, trips=trips)
        # A deterministic transfer-time fixture so that community edits to
        # data/transfer_times.csv cannot make the unit tests brittle.
        cls._tmp = tempfile.NamedTemporaryFile(
            "w", suffix=".csv", delete=False, encoding="utf-8"
        )
        cls._tmp.write(
            "id,from_station,to_station,from_line,to_line,transfer_type,"
            "walk_minutes,run_minutes,source,contributor,measured_at,note\n"
            "X1,琶洲,琶洲,地铁,城际,in_station,10,,实测,test,2026-12-22,fixture\n"
        )
        cls._tmp.close()
        cls.transfer_router = JourneyRouter(
            network=network,
            trips=trips,
            transfer_times_path=Path(cls._tmp.name),
        )

    @classmethod
    def tearDownClass(cls):
        Path(cls._tmp.name).unlink(missing_ok=True)
        cls._tmp.close()

    def test_direct_intercity(self):
        j = self.router.plan("rail:广州东", "rail:深圳", "08:00")
        self.assertEqual(j["transfers"], 0)
        self.assertEqual(j["arrival_time"], "08:57")
        ride = j["legs"][0]
        self.assertEqual(ride["mode"], "intercity")
        self.assertEqual(ride["trip_code"], "C8003")
        self.assertEqual(ride["line_id"], "ic:guangshen")
        self.assertEqual(ride["service_class"], "ticket_12306")

    def test_intercity_transfer(self):
        j = self.router.plan("rail:番禺", "rail:深圳机场", "08:00")
        self.assertEqual(j["transfers"], 1)
        self.assertEqual(j["arrival_time"], "09:41")
        rides = [leg for leg in j["legs"] if leg["type"] == "ride"]
        self.assertEqual([r["trip_code"] for r in rides], ["C4763", "S4811"])
        self.assertTrue(any(leg["type"] == "transfer" for leg in j["legs"]))

    def test_bus_intercity_to_qingyuan(self):
        j = self.router.plan("rail:广州白云", "rail:飞霞", "08:00")
        self.assertEqual(j["transfers"], 0)
        self.assertEqual(j["arrival_time"], "09:40")
        self.assertEqual(j["legs"][0]["service_class"], "bus_intercity")
        self.assertEqual(j["legs"][0]["trip_code"], "C4921")

    def test_bus_intercity_to_zhaoqing(self):
        j = self.router.plan("rail:番禺", "rail:肇庆", "08:00")
        self.assertEqual(j["transfers"], 0)
        self.assertEqual(j["arrival_time"], "10:31")
        self.assertEqual(j["legs"][0]["service_class"], "bus_intercity")

    def test_bus_intercity_to_huizhou(self):
        j = self.router.plan("rail:番禺", "rail:惠州北", "08:00")
        self.assertEqual(j["transfers"], 0)
        self.assertEqual(j["arrival_time"], "10:22")
        self.assertEqual(j["legs"][0]["service_class"], "bus_intercity")

    def test_metro_to_rail_link(self):
        j = self.router.plan("metro:广州:广州东站", "rail:深圳", "08:30")
        self.assertEqual(j["transfers"], 0)
        self.assertEqual(j["legs"][0]["type"], "walk")
        self.assertEqual(j["legs"][0]["minutes"], 5)
        self.assertEqual(j["legs"][1]["trip_code"], "C8005")

    def test_metro_loop_short_direction(self):
        j = self.router.plan("metro:广州:赤沙", "metro:广州:龙潭", "10:00")
        self.assertEqual(j["transfers"], 0)
        self.assertEqual(j["arrival_time"], "10:05")
        self.assertEqual(len(j["legs"]), 1)
        self.assertEqual(j["legs"][0]["line_id"], "gz:G11")

    def test_repo_transfer_file_loads(self):
        self.assertEqual(self.router.transfer_times.load_errors, [])

    def test_transfer_file_direction(self):
        forward = self.transfer_router.plan("metro:广州:琶洲", "rail:广州莲花山", "08:00")
        walk_forward = [leg for leg in forward["legs"] if leg["type"] == "walk"][0]
        self.assertEqual(walk_forward["minutes"], 10.0)
        self.assertEqual(walk_forward["source"], "实测")

        reverse = self.transfer_router.plan("rail:广州莲花山", "metro:广州:琶洲", "08:00")
        walk_reverse = [leg for leg in reverse["legs"] if leg["type"] == "walk"][0]
        self.assertEqual(walk_reverse["minutes"], 5.0)
        self.assertEqual(walk_reverse["source"], "默认")

    def test_transfer_run_mode_uses_default_when_missing(self):
        j = self.transfer_router.plan(
            "metro:广州:琶洲", "rail:广州莲花山", "08:00", transfer_mode="run"
        )
        walk = [leg for leg in j["legs"] if leg["type"] == "walk"][0]
        self.assertEqual(j["transfer_mode"], "run")
        self.assertEqual(walk["minutes"], 3.0)
        self.assertEqual(walk["source"], "默认")

    def test_out_of_station_walk_and_run_defaults(self):
        walk = self.transfer_router.plan("rail:广州长隆", "metro:广州:汉溪长隆", "08:00")
        self.assertEqual(walk["legs"][0]["minutes"], 10.0)
        self.assertEqual(walk["legs"][0]["transfer_type"], "out_of_station")

        run = self.transfer_router.plan(
            "rail:广州长隆", "metro:广州:汉溪长隆", "08:00", transfer_mode="run"
        )
        self.assertEqual(run["legs"][0]["minutes"], 6.0)

    def test_rail_rail_adjacent_link(self):
        j = self.transfer_router.plan("rail:广州南", "rail:番禺", "08:00")
        self.assertEqual(j["legs"][0]["type"], "walk")
        self.assertEqual(j["legs"][0]["minutes"], 10.0)
        self.assertEqual(j["legs"][0]["transfer_type"], "out_of_station")

    def test_same_station(self):
        j = self.router.plan("rail:广州东", "rail:广州东", "08:00")
        self.assertEqual(j["duration_min"], 0)
        self.assertEqual(j["legs"], [])

    def test_before_service_waits_for_first_train(self):
        j = self.router.plan("rail:广州东", "rail:深圳", "03:00")
        self.assertEqual(j["legs"][0]["trip_code"], "C7001")
        self.assertEqual(j["arrival_time"], "07:22")

    def test_arrive_by_latest_departure(self):
        j = self.router.plan_arrive_by("rail:广州东", "rail:深圳", "10:00")
        self.assertEqual(j["departure_time"], "09:00")
        self.assertEqual(j["arrival_time"], "09:57")
        self.assertEqual(j["time_mode"], "arrive")
        self.assertEqual(j["arrive_by"], "10:00")
        later = self.router.plan("rail:广州东", "rail:深圳", "09:01")
        self.assertGreater(parse_hhmm(later["arrival_time"]), 10 * 60)
        with self.assertRaises(LookupError):
            self.router.plan_arrive_by("rail:广州东", "rail:深圳", "05:00")

    def test_after_last_train(self):
        with self.assertRaises(LookupError):
            self.router.plan("rail:广州东", "rail:深圳", "23:30")

    def test_unknown_station(self):
        with self.assertRaises(KeyError):
            self.router.plan("rail:不存在", "rail:深圳", "08:00")


if __name__ == "__main__":
    unittest.main()
