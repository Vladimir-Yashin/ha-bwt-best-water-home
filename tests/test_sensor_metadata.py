import importlib
import asyncio
import datetime as dt
import sys
import types
import unittest
from unittest.mock import patch

from custom_components.bwt_best_water_home.accumulator import WaterAccumulator
from custom_components.bwt_best_water_home.api import BwtDataPoint, BwtDeviceStats


class SensorMetadataTests(unittest.TestCase):
    def setUp(self):
        self._module_names = [
            "homeassistant",
            "homeassistant.components",
            "homeassistant.components.sensor",
            "homeassistant.config_entries",
            "homeassistant.const",
            "homeassistant.core",
            "homeassistant.helpers",
            "homeassistant.helpers.entity_platform",
            "homeassistant.helpers.event",
            "homeassistant.helpers.restore_state",
            "homeassistant.util",
            "homeassistant.util.dt",
            "custom_components.bwt_best_water_home.sensor",
        ]
        self._saved_modules = {name: sys.modules.get(name) for name in self._module_names}

        homeassistant = types.ModuleType("homeassistant")
        components = types.ModuleType("homeassistant.components")
        sensor = types.ModuleType("homeassistant.components.sensor")
        config_entries = types.ModuleType("homeassistant.config_entries")
        const = types.ModuleType("homeassistant.const")
        core = types.ModuleType("homeassistant.core")
        helpers = types.ModuleType("homeassistant.helpers")
        entity_platform = types.ModuleType("homeassistant.helpers.entity_platform")
        event = types.ModuleType("homeassistant.helpers.event")
        restore_state = types.ModuleType("homeassistant.helpers.restore_state")
        util = types.ModuleType("homeassistant.util")
        util_dt = types.ModuleType("homeassistant.util.dt")

        class SensorEntity:
            pass

        class RestoreEntity:
            pass

        setattr(sensor, "SensorDeviceClass", types.SimpleNamespace(WATER="water", WEIGHT="weight"))
        setattr(sensor, "SensorEntity", SensorEntity)
        setattr(sensor, "SensorStateClass", types.SimpleNamespace(
            MEASUREMENT="measurement",
            TOTAL="total",
            TOTAL_INCREASING="total_increasing",
        ))
        setattr(config_entries, "ConfigEntry", object)
        setattr(const, "Platform", types.SimpleNamespace(SENSOR="sensor", BUTTON="button"))
        setattr(const, "UnitOfVolume", types.SimpleNamespace(CUBIC_METERS="m³", LITERS="L"))
        setattr(const, "UnitOfMass", types.SimpleNamespace(KILOGRAMS="kg", GRAMS="g"))
        setattr(core, "HomeAssistant", object)
        setattr(entity_platform, "AddEntitiesCallback", object)
        setattr(event, "async_track_point_in_time", lambda *args, **kwargs: (lambda: None))
        setattr(restore_state, "RestoreEntity", RestoreEntity)
        setattr(util_dt, "now", lambda: None)

        setattr(homeassistant, "components", components)
        setattr(homeassistant, "config_entries", config_entries)
        setattr(homeassistant, "const", const)
        setattr(homeassistant, "core", core)
        setattr(homeassistant, "helpers", helpers)
        setattr(homeassistant, "util", util)
        setattr(components, "sensor", sensor)
        setattr(helpers, "entity_platform", entity_platform)
        setattr(helpers, "event", event)
        setattr(helpers, "restore_state", restore_state)
        setattr(util, "dt", util_dt)

        sys.modules["homeassistant"] = homeassistant
        sys.modules["homeassistant.components"] = components
        sys.modules["homeassistant.components.sensor"] = sensor
        sys.modules["homeassistant.config_entries"] = config_entries
        sys.modules["homeassistant.const"] = const
        sys.modules["homeassistant.core"] = core
        sys.modules["homeassistant.helpers"] = helpers
        sys.modules["homeassistant.helpers.entity_platform"] = entity_platform
        sys.modules["homeassistant.helpers.event"] = event
        sys.modules["homeassistant.helpers.restore_state"] = restore_state
        sys.modules["homeassistant.util"] = util
        sys.modules["homeassistant.util.dt"] = util_dt
        sys.modules.pop("custom_components.bwt_best_water_home.sensor", None)

    def tearDown(self):
        for name, module in self._saved_modules.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module

    def test_daily_water_sensor_uses_home_assistant_valid_water_state_class(self):
        sensor_module = importlib.import_module("custom_components.bwt_best_water_home.sensor")

        self.assertEqual(sensor_module.BwtDailyWaterSensor._attr_device_class, "water")
        self.assertEqual(sensor_module.BwtDailyWaterSensor._attr_state_class, "total_increasing")

    def test_daily_consumption_sensor_names_are_clear_and_coherent(self):
        sensor_module = importlib.import_module("custom_components.bwt_best_water_home.sensor")

        self.assertEqual(sensor_module.BwtDailyWaterSensor._attr_name, "Daily water consumption")
        self.assertEqual(sensor_module.BwtDailySaltSensor._attr_name, "Daily salt consumption")

    def test_existing_unique_ids_and_total_metadata_are_unchanged(self):
        module = importlib.import_module("custom_components.bwt_best_water_home.sensor")
        runtime = types.SimpleNamespace(product_id="product", product_name="Softener")
        entry = types.SimpleNamespace(entry_id="entry", title="Softener")
        for cls, suffix in [(module.BwtWaterTotalSensor, "water_total"), (module.BwtDailyWaterSensor, "daily_water"), (module.BwtDailySaltSensor, "daily_salt")]:
            self.assertEqual(cls(runtime, entry)._attr_unique_id, f"entry_{suffix}")
        self.assertEqual(module.BwtWaterTotalSensor._attr_state_class, "total_increasing")
        self.assertEqual(module.BwtWaterTotalSensor._attr_native_unit_of_measurement, "m³")

    def test_daily_selection_uses_local_date_and_does_not_reuse_yesterday(self):
        module = importlib.import_module("custom_components.bwt_best_water_home.sensor")
        yesterday = BwtDataPoint(dt.datetime(2026, 12, 4, 23, tzinfo=dt.UTC), 227)
        today = BwtDataPoint(dt.datetime(2026, 12, 5, 23, tzinfo=dt.UTC), 52)
        stats = BwtDeviceStats("Litre", [today, yesterday], "Gram", [], "Europe/Brussels", True)
        now = dt.datetime(2026, 12, 5, 23, 30, tzinfo=dt.UTC)
        self.assertEqual(module._daily_point(stats.water_points, stats, now=now), today)
        self.assertIsNone(module._daily_point([yesterday], stats, now=now))
        # A new local day does not inherit yesterday's value before a new poll.
        self.assertIsNone(module._daily_point(stats.water_points, stats, now=now + dt.timedelta(days=1)))
        legacy = BwtDeviceStats("Litre", [yesterday], "Kilogram", [])
        self.assertEqual(module._daily_point(legacy.water_points, legacy, now=now), yesterday)

    def test_daily_entities_expose_today_value_and_period_without_renaming(self):
        module = importlib.import_module("custom_components.bwt_best_water_home.sensor")
        now = dt.datetime.now(dt.UTC)
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        stats = BwtDeviceStats("Litre", [BwtDataPoint(today, 52)], "Gram", [BwtDataPoint(today, 2100)], "UTC", True)
        runtime = types.SimpleNamespace(product_id="product", product_name="Softener", water_accumulator=WaterAccumulator(1000), last_stats=stats)
        entry = types.SimpleNamespace(entry_id="entry", title="Softener")
        water, salt = module.BwtDailyWaterSensor(runtime, entry), module.BwtDailySaltSensor(runtime, entry)
        self.assertEqual(water.native_value, 1052)
        self.assertEqual(salt.native_value, 2100)
        self.assertEqual(salt.native_unit_of_measurement, "g")
        self.assertEqual(water.extra_state_attributes["period_start"], today.isoformat())
        total = module.BwtWaterTotalSensor(runtime, entry)
        self.assertEqual(total.native_value, 1.0)  # Today's partial day is not added to legacy total.

    def test_water_meter_reconciles_rollover_and_restores_after_correction(self):
        module = importlib.import_module("custom_components.bwt_best_water_home.sensor")
        entry = types.SimpleNamespace(entry_id="entry", title="Softener")
        runtime = types.SimpleNamespace(product_id="product", product_name="Softener",
                                        water_accumulator=WaterAccumulator())
        total = module.BwtWaterTotalSensor(runtime, entry)
        meter = module.BwtDailyWaterSensor(runtime, entry)
        today = dt.datetime.now(dt.UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        yesterday = today - dt.timedelta(days=1)
        older = yesterday - dt.timedelta(days=1)
        total._restore_checkpoint({"total_l": 1000, "last_processed": older.isoformat()})
        meter._restore_checkpoint({"period_start": yesterday.isoformat()})  # Old daily entity.
        runtime.last_stats = BwtDeviceStats("Litre", [BwtDataPoint(yesterday, 75)],
                                            "Gram", [], "UTC", True, yesterday)
        with patch.object(module, "_daily_point", return_value=runtime.last_stats.water_points[0]):
            self.assertEqual(meter.native_value, 1075)
        self.assertEqual(total.native_value, 1)
        runtime.last_stats = BwtDeviceStats("Litre", [BwtDataPoint(yesterday, 80)],
                                            "Gram", [], "UTC", True, today)
        self.assertIsNone(meter.native_value)
        runtime.last_stats.water_points.append(BwtDataPoint(today, 5))
        self.assertEqual(meter.native_value, 1085)
        self.assertEqual(total.native_value, 1.08)
        self.assertEqual(meter.native_value, 1085)

        attrs = meter.extra_state_attributes
        runtime.water_accumulator = WaterAccumulator()
        meter = module.BwtDailyWaterSensor(runtime, entry)
        meter._restore_checkpoint(attrs)
        runtime.last_stats.water_points[-1] = BwtDataPoint(today, 3)
        self.assertEqual(meter.native_value, 1085)
        runtime.last_stats.water_points[-1] = BwtDataPoint(today, 12)
        self.assertEqual(meter.native_value, 1092)

    def test_water_meter_includes_short_dst_day_once_at_local_midnight(self):
        module = importlib.import_module("custom_components.bwt_best_water_home.sensor")
        yesterday = dt.datetime(2026, 3, 28, 23, tzinfo=dt.UTC)
        today = dt.datetime(2026, 3, 29, 22, tzinfo=dt.UTC)
        points = [BwtDataPoint(yesterday, 80), BwtDataPoint(today, 5)]
        stats = BwtDeviceStats("Litre", points, "Gram", [], "Europe/Brussels", True, today)
        runtime = types.SimpleNamespace(product_id="product", product_name="Softener",
                                        water_accumulator=WaterAccumulator(), last_stats=stats)
        meter = module.BwtDailyWaterSensor(runtime, types.SimpleNamespace(entry_id="entry"))
        with patch.object(module, "dt", wraps=dt) as clock:
            clock.datetime.now.return_value = today
            self.assertEqual(meter.native_value, 85)
            self.assertIsNone(runtime.water_accumulator.last_processed)
            later = today + dt.timedelta(hours=1)
            runtime.last_stats = BwtDeviceStats("Litre", points, "Gram", [], "Europe/Brussels", True, later)
            clock.datetime.now.return_value = later
            self.assertEqual(meter.native_value, 85)
            self.assertEqual(runtime.water_accumulator.last_processed, yesterday)

    def test_perla_water_meter_does_not_add_latest_closed_bucket_twice(self):
        module = importlib.import_module("custom_components.bwt_best_water_home.sensor")
        points = [BwtDataPoint(dt.datetime(2025, 1, day, tzinfo=dt.UTC), 40) for day in (1, 2)]
        runtime = types.SimpleNamespace(product_id="product", product_name="Softener",
                                        water_accumulator=WaterAccumulator(),
                                        last_stats=BwtDeviceStats("Litre", points, "Gram", []))
        meter = module.BwtDailyWaterSensor(runtime, types.SimpleNamespace(entry_id="entry"))
        self.assertEqual(meter.native_value, 80)

    def test_scheduled_failure_still_schedules_next_poll(self):
        module = importlib.import_module("custom_components.bwt_best_water_home.sensor")
        callbacks = []
        now = dt.datetime(2026, 12, 6, 12, tzinfo=dt.UTC)

        async def fail():
            raise RuntimeError("network unavailable")

        runtime = types.SimpleNamespace(
            product_id="product", product_name="Softener", time_zone="UTC", cron_schedule="0 * * * *",
            async_refresh_and_notify=fail, add_refresh_listener=lambda listener: (lambda: None),
        )
        hass = types.SimpleNamespace(data={"bwt_best_water_home": {"entry": runtime}})
        entry = types.SimpleNamespace(entry_id="entry", title="Softener", async_on_unload=lambda callback: None)

        def schedule(hass, callback, when):
            callbacks.append((callback, when))
            return lambda: None

        with patch.object(module, "async_track_point_in_time", side_effect=schedule), patch.object(module.dt_util, "now", return_value=now):
            asyncio.run(module.async_setup_entry(hass, entry, lambda entities: None))
            with self.assertRaises(RuntimeError):
                asyncio.run(callbacks[0][0](now))
        self.assertEqual(len(callbacks), 2)
        self.assertEqual(callbacks[-1][1], now + dt.timedelta(hours=1))


if __name__ == "__main__":
    unittest.main()
