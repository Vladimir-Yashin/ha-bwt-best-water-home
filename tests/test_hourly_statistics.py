import datetime as dt
import math
import sys
import types
import unittest
from unittest.mock import patch

from custom_components.bwt_best_water_home.api import BwtDataPoint, BwtDeviceStats
from custom_components.bwt_best_water_home.statistics import (
    _unit_factor,
    async_import_hourly_statistics,
    hourly_statistics,
)


NOW = dt.datetime(2026, 12, 6, 12, 30, tzinfo=dt.UTC)
HOUR = dt.timedelta(hours=1)


def point(hour, value):
    return BwtDataPoint(NOW.replace(hour=hour, minute=0), value)


def persisted(rows):
    return [{**row, "start": row["start"].timestamp()} for row in rows]


class HourlyStatisticsTests(unittest.TestCase):
    def test_consumption_is_attributed_to_original_hours_not_poll_time(self):
        rows = hourly_statistics([point(10, 30), point(9, 20)], [], factor=0.001, now=NOW)
        self.assertEqual([r["start"] for r in rows], [point(9, 0).date, point(10, 0).date])
        self.assertEqual([r["state"] for r in rows], [0.02, 0.03])
        self.assertEqual([r["sum"] for r in rows], [0.02, 0.05])

    def test_repeated_poll_and_restart_do_not_double_count(self):
        points = [point(9, 20), point(10, 30)]
        rows = hourly_statistics(points, [], factor=0.001, now=NOW)
        restored = hourly_statistics(points, persisted(rows), factor=0.001, now=NOW)
        self.assertEqual(restored, rows)

    def test_corrections_recompute_subsequent_sums_in_both_directions(self):
        rows = hourly_statistics([point(8, 100), point(9, 20), point(10, 30)], [], factor=0.001, now=NOW)
        for corrected, expected in [(40, [0.14, 0.17]), (10, [0.11, 0.14])]:
            with self.subTest(corrected=corrected):
                result = hourly_statistics([point(9, corrected), point(10, 30)], persisted(rows), factor=0.001, now=NOW)
                self.assertEqual([r["sum"] for r in result], expected)

    def test_correction_of_first_record_does_not_create_reset(self):
        previous = [{"start": point(9, 0).date.timestamp(), "state": 0.02, "sum": 2.02}]
        result = hourly_statistics([point(9, 10)], previous, factor=0.001, now=NOW)
        self.assertEqual(result[0]["sum"], 2.01)

    def test_missing_api_reading_preserves_existing_hour(self):
        rows = hourly_statistics([point(9, 20), point(10, 30), point(11, 40)], [], factor=0.001, now=NOW)
        result = hourly_statistics([point(9, 25), point(11, 40)], persisted(rows), factor=0.001, now=NOW)
        self.assertEqual([r["state"] for r in result], [0.025, 0.03, 0.04])
        self.assertEqual(result[-1]["sum"], 0.095)

    def test_missing_new_hour_is_not_fabricated_as_zero(self):
        result = hourly_statistics([point(9, 20), point(11, 40)], [], factor=0.001, now=NOW)
        self.assertEqual(len(result), 2)
        self.assertEqual(result[-1]["sum"], 0.06)

    def test_sliding_48_hour_window_preserves_baseline(self):
        first = NOW.replace(minute=0) - 48 * HOUR
        points = [BwtDataPoint(first + n * HOUR, 10) for n in range(48)]
        rows = hourly_statistics(points, [], factor=0.001, now=NOW)
        next_points = points[1:] + [BwtDataPoint(first + 48 * HOUR, 20)]
        result = hourly_statistics(next_points, persisted(rows), factor=0.001, now=NOW + HOUR)
        self.assertEqual(result[0]["sum"], 0.02)
        self.assertEqual(result[-1]["sum"], 0.5)

    def test_gap_longer_than_lookback_keeps_total_without_inventing_usage(self):
        previous = [{"start": (NOW - dt.timedelta(days=10)).timestamp(), "state": 0.1, "sum": 4.5}]
        result = hourly_statistics([point(11, 20)], previous, factor=0.001, now=NOW)
        self.assertEqual(result[0]["sum"], 4.52)

    def test_open_hour_and_empty_response_are_not_imported(self):
        self.assertEqual(hourly_statistics([point(12, 10)], [], factor=1, now=NOW), [])
        self.assertEqual(hourly_statistics([], [], factor=1, now=NOW), [])

    def test_duplicate_hour_is_counted_once_and_conflict_rejected(self):
        rows = hourly_statistics([point(11, 10), point(11, 10)], [], factor=1, now=NOW)
        self.assertEqual(rows[0]["sum"], 10)
        with self.assertRaises(ValueError):
            hourly_statistics([point(11, 10), point(11, 20)], [], factor=1, now=NOW)

    def test_dst_repeated_local_hour_remains_two_distinct_utc_hours(self):
        points = [
            BwtDataPoint(dt.datetime.fromisoformat("2026-10-25T02:00:00+02:00"), 10),
            BwtDataPoint(dt.datetime.fromisoformat("2026-10-25T02:00:00+01:00"), 20),
        ]
        now = dt.datetime(2026, 10, 25, 3, tzinfo=dt.UTC)
        result = hourly_statistics(points, [], factor=1, now=now)
        self.assertEqual(result[1]["start"] - result[0]["start"], HOUR)
        self.assertEqual(result[-1]["sum"], 30)

    def test_invalid_values_and_timestamps_are_rejected(self):
        invalid = [point(11, -1), point(11, math.nan), point(11, math.inf),
                   BwtDataPoint(NOW.replace(tzinfo=None), 10),
                   BwtDataPoint(NOW - HOUR, 10),
                   BwtDataPoint(NOW.replace(minute=0) - 49 * HOUR, 10)]
        for p in invalid:
            with self.subTest(point=p), self.assertRaises(ValueError):
                hourly_statistics([p], [], factor=1, now=NOW)

    def test_salt_mass_and_water_volume_units_are_normalized(self):
        self.assertEqual(2100 * _unit_factor("Gram", "salt"), 2.1)
        self.assertEqual(2.1 * _unit_factor("Kilogram", "salt"), 2.1)
        self.assertEqual(1000 * _unit_factor("Litre", "water"), 1)
        self.assertEqual(_unit_factor("m³", "water"), 1)
        for metric, unit in [("water", "Gram"), ("salt", "Litre"), ("water", None)]:
            with self.subTest(metric=metric, unit=unit), self.assertRaises(ValueError):
                _unit_factor(unit, metric)


class RecorderImportTests(unittest.IsolatedAsyncioTestCase):
    async def test_recorder_contract_and_idempotent_import_for_both_metrics(self):
        database = {}
        metadata = {}
        reads = []

        def get_last(hass, count, statistic_id, convert, fields):
            reads.append((count, convert, fields))
            rows = database.get(statistic_id, [])
            return {statistic_id: persisted(rows[-count:])} if rows else {}

        def add(hass, meta, rows):
            statistic_id = meta["statistic_id"]
            metadata[statistic_id] = meta
            old = {r["start"]: r for r in database.get(statistic_id, [])}
            old.update({r["start"]: r for r in rows})
            database[statistic_id] = sorted(old.values(), key=lambda row: row["start"])

        async def execute(fn, *args):
            return fn(*args)

        recorder = types.ModuleType("homeassistant.components.recorder")
        recorder.get_instance = lambda hass: types.SimpleNamespace(async_add_executor_job=execute)
        models = types.ModuleType("homeassistant.components.recorder.models")
        models.StatisticMeanType = types.SimpleNamespace(NONE=0)
        statistics = types.ModuleType("homeassistant.components.recorder.statistics")
        statistics.get_last_statistics = get_last
        statistics.async_add_external_statistics = add
        util = types.ModuleType("homeassistant.util")
        util.slugify = lambda value: value.lower()
        conversions = types.ModuleType("homeassistant.util.unit_conversion")
        conversions.VolumeConverter = types.SimpleNamespace(UNIT_CLASS="volume")
        conversions.MassConverter = types.SimpleNamespace(UNIT_CLASS="mass")
        modules = {m.__name__: m for m in (recorder, models, statistics, util, conversions)}
        entry = types.SimpleNamespace(entry_id="ENTRY1")
        current = dt.datetime.now(dt.UTC).replace(minute=0, second=0, microsecond=0)
        stats = BwtDeviceStats("Litre", [BwtDataPoint(current - HOUR, 30)], "Gram", [BwtDataPoint(current - HOUR, 2100)])
        with patch.dict(sys.modules, modules):
            await async_import_hourly_statistics(None, entry, "Softener", stats)
            await async_import_hourly_statistics(None, entry, "Softener", stats)
            # A request started in the preceding hour may finish after rollover.
            # Its first bucket is still valid relative to the requested window.
            slow_stats = BwtDeviceStats(
                "Litre", [BwtDataPoint(current - 49 * HOUR, 10)], "Gram", [],
                until_date=current - HOUR - dt.timedelta(milliseconds=1),
            )
            await async_import_hourly_statistics(None, types.SimpleNamespace(entry_id="SLOW"), "Softener", slow_stats)
        water_id = "bwt_best_water_home:entry1_water_consumption"
        salt_id = "bwt_best_water_home:entry1_salt_consumption"
        self.assertEqual(len(database[water_id]), 1)
        self.assertEqual(database[water_id][0]["sum"], 0.03)
        self.assertEqual(database[salt_id][0]["sum"], 2.1)
        self.assertEqual(metadata[water_id]["unit_of_measurement"], "m³")
        self.assertEqual(metadata[salt_id]["unit_of_measurement"], "kg")
        self.assertEqual(metadata[salt_id]["unit_class"], "mass")
        self.assertEqual(metadata[water_id]["mean_type"], 0)
        self.assertTrue(metadata[water_id]["has_sum"])
        self.assertEqual(metadata[water_id]["source"], "bwt_best_water_home")
        self.assertEqual(database["bwt_best_water_home:slow_water_consumption"][0]["sum"], 0.01)
        self.assertTrue(all(r == (49, False, {"state", "sum"}) for r in reads))


if __name__ == "__main__":
    unittest.main()
