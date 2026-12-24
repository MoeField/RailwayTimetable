import unittest

from fastapi.testclient import TestClient

from railwaytimetable.api import app, router


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def test_health(self):
        r = self.client.get("/api/health")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["service_date"], router.network["meta"]["effective_date"])
        self.assertEqual(body["intercity_stations"], 107)
        self.assertEqual(body["bus_intercity_lines"], 6)
        self.assertEqual(body["ticket_12306_lines"], 9)
        self.assertGreaterEqual(body["intercity_trips"], 400)
        self.assertEqual(
            sum(body["intercity_trips_by_service_class"].values()),
            body["intercity_trips"],
        )
        self.assertGreater(body["intercity_trips_by_service_class"].get("bus_intercity", 0), 250)
        self.assertGreater(body["intercity_trips_by_service_class"].get("ticket_12306", 0), 100)
        self.assertEqual(body["metro_patterns"], 104)
        self.assertGreaterEqual(body["transfer_time_entries"], 1)
        self.assertEqual(body["transfer_time_errors"], [])

    def test_plan(self):
        request = {
            "origin": "metro:广州:广州东站",
            "destination": "rail:深圳",
            "departure_time": "08:30",
        }
        r = self.client.post("/api/plan", json=request)
        self.assertEqual(r.status_code, 200)
        body = r.json()
        expected = router.plan(request["origin"], request["destination"], request["departure_time"])
        self.assertEqual(body["arrival_time"], expected["arrival_time"])
        self.assertEqual(body["transfer_mode"], expected["transfer_mode"])
        self.assertEqual(body["service_date"], router.network["meta"]["effective_date"])
        self.assertEqual([leg["type"] for leg in body["legs"]], [leg["type"] for leg in expected["legs"]])
        self.assertEqual(body["legs"][0]["type"], "walk")

    def test_unknown_station_is_404(self):
        r = self.client.post(
            "/api/plan",
            json={"origin": "rail:不存在", "destination": "rail:深圳", "departure_time": "08:00"},
        )
        self.assertEqual(r.status_code, 404)

    def test_plan_arrive_by(self):
        r = self.client.post(
            "/api/plan",
            json={
                "origin": "rail:广州东",
                "destination": "rail:深圳",
                "departure_time": "10:00",
                "time_mode": "arrive",
            },
        )
        self.assertEqual(r.status_code, 200)
        body = r.json()
        expected = router.plan_arrive_by("rail:广州东", "rail:深圳", "10:00")
        self.assertEqual(body["departure_time"], expected["departure_time"])
        self.assertEqual(body["arrival_time"], expected["arrival_time"])
        self.assertEqual(body["time_mode"], "arrive")

    def test_plan_transfer_mode(self):
        r = self.client.post(
            "/api/plan",
            json={
                "origin": "rail:广州长隆",
                "destination": "metro:广州:汉溪长隆",
                "departure_time": "08:00",
                "transfer_mode": "run",
            },
        )
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["transfer_mode"], "run")
        self.assertEqual(body["legs"][0]["transfer_type"], "out_of_station")
        self.assertLess(body["legs"][0]["minutes"], 10.0)

    def test_station_categories(self):
        r = self.client.get("/api/stations")
        self.assertEqual(r.status_code, 200)
        by_id = {s["id"]: s for s in r.json()}
        self.assertEqual(by_id["rail:广州白云"]["service_class"], "both")
        self.assertEqual(by_id["rail:广州东"]["service_class"], "ticket_12306")
        self.assertEqual(by_id["rail:惠州北"]["service_class"], "bus_intercity")
        self.assertEqual(by_id["rail:佛山西"]["service_class"], "bus_intercity")

    def test_map_page(self):
        r = self.client.get("/map.html")
        self.assertEqual(r.status_code, 200)
        self.assertIn("路径规划", r.text)


if __name__ == "__main__":
    unittest.main()
