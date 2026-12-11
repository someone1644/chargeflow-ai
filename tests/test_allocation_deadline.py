"""Tests for the deadline-aware station recommendation (POST /allocate)."""

import os
import sys
import unittest
from datetime import datetime

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, PROJECT_ROOT)

from fastapi import HTTPException

from backend.app.api import stations as stations_api
from backend.app.api.allocation import AllocateRequest, allocate, parse_deadline


class ParseDeadlineTests(unittest.TestCase):
    NOW = datetime(2026, 8, 19, 17, 30)

    def test_later_today(self):
        self.assertEqual(parse_deadline("19:15", self.NOW), datetime(2026, 8, 19, 19, 15))

    def test_earlier_time_means_tomorrow(self):
        self.assertEqual(parse_deadline("07:00", self.NOW), datetime(2026, 8, 20, 7, 0))

    def test_iso_and_empty(self):
        self.assertEqual(parse_deadline("2026-08-19T18:00", self.NOW), datetime(2026, 8, 19, 18, 0))
        self.assertIsNone(parse_deadline("", self.NOW))

    def test_invalid(self):
        with self.assertRaises(HTTPException):
            parse_deadline("soon", self.NOW)


class AllocateDeadlineTests(unittest.TestCase):
    def setUp(self):
        stations_api._state = None
        self.state = stations_api.get_state()
        self.state.inject_peak_demand()  # ST01 has a long queue at 17:30

    def tearDown(self):
        stations_api._state = None

    def _req(self, deadline):
        # Standing right next to ST01 (Central Chennai)
        return AllocateRequest(latitude=13.0827, longitude=80.2707, current_soc=20, target_soc=80,
                               max_charge_rate_kw=60, deadline=deadline)

    def test_without_deadline_every_station_has_timing(self):
        r = allocate(self._req(None))
        for s in [r["recommended"], *r["alternatives"]]:
            self.assertIn("ready_at", s["timing"])
            self.assertNotIn("meets_deadline", s["timing"])
        self.assertIsNone(r["deadline"])

    def test_on_time_stations_ranked_first(self):
        r = allocate(self._req("18:45"))
        flags = [s["timing"]["meets_deadline"] for s in [r["recommended"], *r["alternatives"]]]
        self.assertEqual(flags, sorted(flags, reverse=True))  # all True before any False
        self.assertTrue(r["recommended"]["timing"]["meets_deadline"])
        self.assertEqual(r["recommended"]["rank"], 1)

    def test_impossible_deadline_gives_note(self):
        r = allocate(self._req("17:40"))  # 10 minutes is not enough anywhere
        self.assertFalse(r["recommended"]["timing"]["meets_deadline"])
        self.assertIsNotNone(r["deadline_note"])
        readies = [s["timing"]["ready_at"] for s in [r["recommended"], *r["alternatives"]]]
        self.assertEqual(readies, sorted(readies))  # earliest finish recommended


if __name__ == "__main__":
    unittest.main()
