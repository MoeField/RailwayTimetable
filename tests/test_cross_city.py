"""Cross-city metro connections (Dongguan–Shenzhen shuttle, no pure DG–GZ link)."""
from __future__ import annotations

import unittest

from railwaytimetable.router import JourneyRouter
from railwaytimetable.transfer_times import default_minutes


class CrossCityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.router = JourneyRouter()

    def test_meitang_shenzhen_institute_shuttle_is_20_minutes(self):
        j = self.router.plan("metro:东莞:梅塘", "metro:深圳:深理工", "08:00")
        self.assertEqual(j["duration_min"], 20.0)
        self.assertEqual(j["arrival_time"], "08:20")
        self.assertEqual(j["transfers"], 0)
        self.assertEqual(len(j["legs"]), 1)
        leg = j["legs"][0]
        self.assertEqual(leg["type"], "walk")
        self.assertEqual(leg["transfer_type"], "shuttle")
        self.assertEqual(leg["minutes"], 20.0)
        self.assertEqual((leg["from"]["name"], leg["to"]["name"]), ("梅塘", "深理工"))

    def test_dongguan_line1_to_shenzhen_line6_branch(self):
        # From Dongguan West, the shuttle is the only way to reach 深理工;
        # continuing to 光明城 uses the Shenzhen Line 6 Branch.
        j = self.router.plan("metro:东莞:东莞西站", "metro:深圳:深理工", "08:00")
        shuttle = [leg for leg in j["legs"] if leg.get("transfer_type") == "shuttle"]
        self.assertEqual(len(shuttle), 1)
        self.assertEqual(shuttle[0]["minutes"], 20.0)
        rides = [leg for leg in j["legs"] if leg["type"] == "ride"]
        self.assertEqual(rides[0]["line_id"], "dg:1")
        self.assertEqual(rides[0]["from"]["name"], "东莞西站")

        j2 = self.router.plan("metro:东莞:梅塘", "metro:深圳:光明城", "08:00")
        shuttle2 = [leg for leg in j2["legs"] if leg.get("transfer_type") == "shuttle"]
        self.assertEqual(len(shuttle2), 1)
        rides2 = [leg for leg in j2["legs"] if leg["type"] == "ride"]
        self.assertEqual(rides2[-1]["line_id"], "sz:SZ6_Z")
        self.assertTrue(all(leg["wait_min"] >= 0 for leg in rides2))

    def test_no_guangzhou_dongguan_pure_metro_shuttle_link(self):
        # There is no equivalent short metro-to-metro shuttle today; the
        # planner uses the 东莞西站 rail links for Guangzhou and does not
        # invent an approximate bus link.
        links = [
            tr
            for tr in self.router.network["transfers"]
            if tr.get("transfer_type") == "shuttle"
        ]
        self.assertTrue(links)
        for tr in links:
            cities = {
                self.router.stations[tr["from"]]["city"],
                self.router.stations[tr["to"]]["city"],
            }
            self.assertNotIn("广州", cities)
        self.assertEqual(default_minutes("shuttle", True, True, "walk"), 20.0)
        self.assertEqual(default_minutes("shuttle", True, True, "run"), 20.0)


if __name__ == "__main__":
    unittest.main()
