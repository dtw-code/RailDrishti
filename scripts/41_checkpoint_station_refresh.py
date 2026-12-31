"""Offline regression checks for the rolling station-master repair.

Run: python scripts/41_checkpoint_station_refresh.py
Uses local temporary Parquet files. No AWS, Hugging Face or weather calls.
"""
from __future__ import annotations

import datetime as dt
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pandas as pd
from api import artefacts
from gatetime import config, recent, stations, wxgrid

spec = importlib.util.spec_from_file_location("refresh", ROOT / "scripts/33_refresh_index.py")
refresh = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(refresh)


def master_frame() -> pd.DataFrame:
    return pd.DataFrame([
        ["A", "Existing name", "UP", "NR", 26.5, 80.5, stations.SRC_RAILRADAR],
        ["OLD", "Old station", None, None, None, None, stations.SRC_UNLOCATED],
    ], columns=stations.COLUMNS)


def day_frame(day: dt.date, station: str) -> pd.DataFrame:
    rows = []
    for number, status in [("10001", "completed"), ("10002", "cancelled")]:
        for seq, code in [(1, "A"), (2, station)]:
            now = pd.Timestamp(day) + pd.Timedelta(hours=seq)
            arrived = status == "completed"
            rows.append(dict(train_number=number, train_name=number,
                             category="test", start_date=day, status=status,
                             seq=seq, station_code=code, scheduled_arrival=now,
                             scheduled_departure=now, actual_arrival=now if arrived else pd.NaT,
                             actual_departure=now if arrived else pd.NaT,
                             arrival_reported=arrived, departure_reported=arrived,
                             arrival_delay_min=0 if arrived else None,
                             departure_delay_min=0 if arrived else None,
                             run_quality="test"))
    return pd.DataFrame(rows, columns=recent.COLUMNS)


class StationRefreshTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name)
        cfg = patch.object(config, "DATA", self.data)
        cfg.start()
        self.addCleanup(cfg.stop)
        self.reset_refresh()

    @staticmethod
    def reset_refresh():
        refresh.ok = True
        refresh.actions = []
        refresh.DRY = False
        refresh.FORCE_GRID = False

    def seed_master(self):
        master_frame().to_parquet(stations.path(), index=False)

    def test_rolling_refresh_and_idempotence(self):
        self.seed_master()
        # Ten old days; OLD occurs only on the outgoing first day. NEW occurs
        # on the incoming day. A replacement from the new window would swap
        # them at equal cardinality, so a mere row count guard misses this.
        days = [dt.date(2026, 12, 18) + dt.timedelta(days=i) for i in range(11)]
        for i, day in enumerate(days[:-1]):
            path = recent.day_path(day)
            path.parent.mkdir(exist_ok=True)
            day_frame(day, "OLD" if i == 0 else "A").to_parquet(path, index=False)
        grid = SimpleNamespace(last_hour=pd.Timestamp.now().normalize() + pd.Timedelta(days=6))
        with (patch.object(refresh, "seed_from_published"),
              patch.object(recent, "available_days", return_value=days),
              patch.object(recent, "fetch_day", side_effect=lambda day: day_frame(day, "NEW")) as fetch,
              patch.object(stations, "build", side_effect=AssertionError("must not rebuild seeded master")),
              patch.object(wxgrid, "grid", return_value=grid)):
            self.assertEqual(refresh.main(), 0)
            after = stations.load().set_index("code")
            self.assertEqual(set(after.index), {"A", "OLD", "NEW"})
            pd.testing.assert_frame_equal(after.loc[["A", "OLD"]], master_frame().set_index("code"), check_dtype=False)
            self.assertEqual(after.loc["NEW", "source"], stations.SRC_UNLOCATED)
            self.assertTrue(pd.isna(after.loc["NEW", "lat"]))
            self.assertEqual(recent.local_days(), days[1:])
            self.assertEqual(fetch.call_count, 1)
            log = json.loads((self.data / "refresh_log.json").read_text())
            self.assertEqual(log["new_station_codes"], 1)
            previous_bytes = stations.path().read_bytes()
            version = artefacts.local_version(self.data)
            self.assertIsNotNone(version)
            self.reset_refresh()
            self.assertEqual(refresh.main(), 0)
            self.assertEqual(stations.path().read_bytes(), previous_bytes)
            self.assertEqual(artefacts.local_version(self.data), version)
            self.assertEqual(fetch.call_count, 1)

    def test_equal_count_swap_is_rejected_before_write(self):
        self.seed_master()
        original = stations.path().read_bytes()
        swapped = master_frame().replace({"OLD": "NEW"})
        with patch.object(stations, "add_observed_codes", return_value=swapped):
            self.assertEqual(refresh.refresh_station_master(pd.DataFrame({"station_code": ["A", "NEW"]})), 0)
        self.assertFalse(refresh.ok)
        self.assertEqual(stations.path().read_bytes(), original)

    def test_missing_observed_code_is_rejected_before_write(self):
        self.seed_master()
        original = stations.path().read_bytes()
        with patch.object(stations, "add_observed_codes", return_value=master_frame()):
            self.assertEqual(refresh.refresh_station_master(pd.DataFrame({"station_code": ["NEW"]})), 0)
        self.assertFalse(refresh.ok)
        self.assertEqual(stations.path().read_bytes(), original)

    def test_bootstrap_missing_master(self):
        with patch.object(stations, "fetch_datameet", return_value=master_frame().iloc[:1]):
            self.assertEqual(refresh.refresh_station_master(pd.DataFrame({"station_code": ["NEW"]})), 2)
        self.assertTrue(refresh.ok)
        self.assertEqual(set(stations.load()["code"]), {"A", "NEW"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
