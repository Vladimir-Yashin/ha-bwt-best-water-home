import asyncio
import datetime as dt
import importlib
import sys
import types
import unittest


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
            hass = None

        class RestoreSensor(SensorEntity):
            last_sensor_data = None
            last_state = None

            async def async_added_to_hass(self):
                pass

            async def async_get_last_sensor_data(self):
                return self.last_sensor_data

            async def async_get_last_state(self):
                return self.last_state

        class RestoreEntity:
            pass

        setattr(sensor, "SensorDeviceClass", types.SimpleNamespace(WATER="water", WEIGHT="weight", VOLUME="volume", PRESSURE="pressure", TIMESTAMP="timestamp"))
        setattr(sensor, "SensorEntity", SensorEntity)
        setattr(sensor, "RestoreSensor", RestoreSensor)
        setattr(sensor, "SensorStateClass", types.SimpleNamespace(
            MEASUREMENT="measurement",
            TOTAL="total",
            TOTAL_INCREASING="total_increasing",
        ))
        setattr(config_entries, "ConfigEntry", object)
        setattr(const, "Platform", types.SimpleNamespace(SENSOR="sensor", BUTTON="button"))
        setattr(const, "UnitOfVolume", types.SimpleNamespace(CUBIC_METERS="m³", LITERS="L"))
        setattr(const, "EntityCategory", types.SimpleNamespace(DIAGNOSTIC="diagnostic"))
        setattr(const, "UnitOfPressure", types.SimpleNamespace(BAR="bar"))
        setattr(const, "UnitOfMass", types.SimpleNamespace(KILOGRAMS="kg", GRAMS="g"))
        setattr(core, "HomeAssistant", object)
        setattr(entity_platform, "AddEntitiesCallback", object)
        self.scheduled = []
        setattr(event, "async_track_point_in_time", lambda hass, action, when: self.scheduled.append(action) or (lambda: None))
        setattr(restore_state, "RestoreEntity", RestoreEntity)
        setattr(util_dt, "now", lambda: dt.datetime(2026, 12, 15, 12, 0, tzinfo=dt.UTC))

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
        self.assertEqual(sensor_module.BwtDailyWaterSensor._attr_state_class, "total")

    def test_daily_consumption_sensor_names_are_clear_and_coherent(self):
        sensor_module = importlib.import_module("custom_components.bwt_best_water_home.sensor")

        self.assertEqual(sensor_module.BwtDailyWaterSensor._attr_name, "Daily water consumption")
        self.assertEqual(sensor_module.BwtDailySaltSensor._attr_name, "Daily salt consumption")

    def test_status_sensors_read_runtime_status(self):
        sensor_module = importlib.import_module("custom_components.bwt_best_water_home.sensor")
        from custom_components.bwt_best_water_home.api import BwtSkylineStatus

        runtime = self._runtime()
        entry = types.SimpleNamespace(entry_id="e", title="Perla")
        sensors = {d.key: sensor_module.BwtStatusSensor(runtime, entry, d) for d in sensor_module.STATUS_SENSORS}

        self.assertIsNone(sensors["status"].native_value)
        self.assertIsNone(sensors["status"].extra_state_attributes)
        self.assertIsNone(sensors["hardness_in"].native_unit_of_measurement)

        runtime.last_status = BwtSkylineStatus(
            product_status="Ok", open_notifications=("Salt low",), hardness_in=21, hardness_unit="FrenchHardness",
            capacity_l=2992, pressure_bar=3,
        )
        self.assertEqual(sensors["status"].native_value, "Ok")
        self.assertEqual(sensors["status"].extra_state_attributes["open_notifications"], ["Salt low"])
        self.assertEqual(sensors["hardness_in"].native_value, 21)
        self.assertEqual(sensors["hardness_in"].native_unit_of_measurement, "°fH")
        self.assertEqual(sensors["softening_capacity"].native_unit_of_measurement, "L")
        self.assertEqual(sensors["pressure_setting"].native_unit_of_measurement, "bar")
        self.assertEqual(sensors["hardness_in"]._attr_entity_category, "diagnostic")
        self.assertFalse(hasattr(sensors["status"], "_attr_entity_category"))
        self.assertEqual(sensors["status"]._attr_unique_id, "e_status")

    def _runtime(self, **kwargs):
        values = {
            "product_id": "p", "product_name": "Perla", "last_stats": None, "last_status": None,
            "last_success": None, "last_status_success": None,
        }
        values.update(kwargs)
        return types.SimpleNamespace(**values)

    def _restore(self, sensor, value=None, unit=None, attributes=None):
        sensor.last_sensor_data = types.SimpleNamespace(native_value=value, native_unit_of_measurement=unit)
        sensor.last_state = types.SimpleNamespace(attributes=attributes or {})
        asyncio.run(sensor.async_added_to_hass())

    def test_sensors_show_restored_state_until_first_refresh(self):
        sensor_module = importlib.import_module("custom_components.bwt_best_water_home.sensor")
        from custom_components.bwt_best_water_home.api import BwtDataPoint, BwtDeviceStats, BwtSkylineStatus

        runtime = self._runtime()
        entry = types.SimpleNamespace(entry_id="e", title="Perla")
        daily = sensor_module.BwtDailySaltSensor(runtime, entry)
        self._restore(daily, value=120.0, unit="kg")
        self.assertEqual(daily.native_value, 120.0)
        self.assertEqual(daily.native_unit_of_measurement, "kg")

        status = sensor_module.BwtStatusSensor(runtime, entry, sensor_module.STATUS_SENSORS[0])
        self._restore(status, value="Ok", attributes={"title": "Fine", "friendly_name": "x", "unit_of_measurement": "y"})
        self.assertEqual(status.native_value, "Ok")
        self.assertEqual(status.extra_state_attributes["title"], "Fine")
        self.assertNotIn("friendly_name", status.extra_state_attributes)

        point = BwtDataPoint(dt.datetime(2026, 12, 1, tzinfo=dt.UTC), 7.0)
        runtime.last_stats = BwtDeviceStats("Litre", [point], "Gram", [point])
        runtime.last_status = BwtSkylineStatus(product_status="Warning")
        self.assertEqual(daily.native_value, 7.0)
        self.assertEqual(daily.native_unit_of_measurement, "g")
        self.assertEqual(status.native_value, "Warning")

    def test_water_total_restores_accumulator_and_keeps_counting(self):
        sensor_module = importlib.import_module("custom_components.bwt_best_water_home.sensor")
        from custom_components.bwt_best_water_home.api import BwtDataPoint, BwtDeviceStats

        runtime = self._runtime()
        entry = types.SimpleNamespace(entry_id="e", title="Perla")
        total = sensor_module.BwtWaterTotalSensor(runtime, entry)
        self.assertIsNone(total.native_value)

        self._restore(total, value=1.5, attributes={"total_l": 1500.0, "last_processed": "2026-12-01T00:00:00+00:00", "friendly_name": "x"})
        self.assertEqual(total.native_value, 1.5)
        self.assertEqual(set(total.extra_state_attributes), {"total_l", "last_processed", "source", "warning"})

        runtime.last_stats = BwtDeviceStats("Litre", [
            BwtDataPoint(dt.datetime(2026, 12, 1, tzinfo=dt.UTC), 999.0),
            BwtDataPoint(dt.datetime(2026, 12, 2, tzinfo=dt.UTC), 250.0),
        ], "Gram", [])
        self.assertEqual(total.native_value, 1.75)

    def test_meter_reconciles_late_readings_and_restores_after_correction(self):
        module = importlib.import_module("custom_components.bwt_best_water_home.sensor")
        from custom_components.bwt_best_water_home.api import BwtDataPoint, BwtDeviceStats

        runtime = self._runtime()
        entry = types.SimpleNamespace(entry_id="e", title="Perla")
        meter = module.BwtWaterTotalHourlySensor(runtime, entry)
        midnight = dt.datetime(2026, 12, 6, tzinfo=dt.UTC)
        yesterday = midnight - dt.timedelta(days=1)
        older = yesterday - dt.timedelta(days=1)
        self._restore(meter, value=1000, unit="L", attributes={"total_l": 1000, "last_processed": older.isoformat()})
        self.assertEqual(meter.native_value, 1000)

        runtime.last_stats = BwtDeviceStats(
            "Litre", [], "Gram", [], BwtDataPoint(yesterday, 75), midnight - dt.timedelta(hours=1),
        )
        self.assertEqual(meter.native_value, 1075)

        # No bucket for today yet. Yesterday is still provisional for the meter.
        runtime.last_stats = BwtDeviceStats(
            "Litre", [BwtDataPoint(yesterday, 80)], "Gram", [BwtDataPoint(yesterday, 900)], until_date=midnight,
        )
        self.assertEqual(module.BwtDailyWaterSensor(runtime, entry).native_value, 80)
        self.assertEqual(module.BwtDailySaltSensor(runtime, entry).native_value, 900)
        self.assertEqual(meter.native_value, 1080)
        self.assertEqual(meter.accumulator.last_processed, older)

        def poll(today_l):
            runtime.last_stats = BwtDeviceStats(
                "Litre", [BwtDataPoint(yesterday, 85)], "Gram", [],
                BwtDataPoint(midnight, today_l), midnight + dt.timedelta(hours=1),
            )
            return meter.native_value

        self.assertEqual(poll(5), 1090)
        self.assertEqual(meter.accumulator.last_processed, yesterday)
        self.assertEqual(poll(5), 1090)
        attrs = meter.extra_state_attributes
        meter = module.BwtWaterTotalHourlySensor(runtime, entry)
        runtime.last_stats = None
        self._restore(meter, value=1090, unit="L", attributes=attrs)
        self.assertEqual(meter.native_value, 1090)
        self.assertEqual(poll(3), 1090)
        self.assertEqual(poll(12), 1097)

    def test_meter_includes_short_dst_day_once_at_local_midnight(self):
        module = importlib.import_module("custom_components.bwt_best_water_home.sensor")
        from custom_components.bwt_best_water_home.api import BwtDataPoint, BwtDeviceStats

        yesterday = dt.datetime(2026, 3, 28, 23, tzinfo=dt.UTC)
        today = dt.datetime(2026, 3, 29, 22, tzinfo=dt.UTC)
        runtime = self._runtime()
        meter = module.BwtWaterTotalHourlySensor(runtime, types.SimpleNamespace(entry_id="e"))
        for hours, checkpoint in [(0, None), (1, None), (2, yesterday)]:
            runtime.last_stats = BwtDeviceStats(
                "Litre", [BwtDataPoint(yesterday, 80)], "Gram", [],
                BwtDataPoint(today, 5), today + dt.timedelta(hours=hours),
            )
            self.assertEqual(meter.native_value, 85)
            self.assertEqual(meter.accumulator.last_processed, checkpoint)

    def test_last_refresh_sensor(self):
        sensor_module = importlib.import_module("custom_components.bwt_best_water_home.sensor")
        runtime = self._runtime()
        sensor = sensor_module.BwtLastRefreshSensor(runtime, types.SimpleNamespace(entry_id="e", title="Perla"))
        restored = dt.datetime(2026, 12, 14, 2, 0, tzinfo=dt.UTC)
        self._restore(sensor, value=restored)
        self.assertEqual(sensor.native_value, restored)
        self.assertEqual(sensor._attr_device_class, "timestamp")

        runtime.last_success = dt.datetime(2026, 12, 15, 2, 0, tzinfo=dt.UTC)
        self.assertEqual(sensor.native_value, runtime.last_success)

    def test_failed_scheduled_refresh_still_schedules_the_next_one(self):
        sensor_module = importlib.import_module("custom_components.bwt_best_water_home.sensor")

        class Runtime:
            product_id = "p"
            product_name = "Perla"
            last_stats = last_status = last_success = shadow_type = None
            time_zone = "UTC"
            cron_schedule = "0 2 * * *"

            async def async_refresh_and_notify(self):
                raise RuntimeError("BWT down")

            def add_refresh_listener(self, listener):
                return lambda: None

        runtime = Runtime()
        entry = types.SimpleNamespace(entry_id="e", title="Perla", async_on_unload=lambda f: None)
        hass = types.SimpleNamespace(data={"bwt_best_water_home": {"e": runtime}})

        async def run():
            await sensor_module.async_setup_entry(hass, entry, lambda entities: None)
            self.assertEqual(len(self.scheduled), 1)
            with self.assertLogs("custom_components.bwt_best_water_home", "WARNING"):
                await self.scheduled[0](dt.datetime(2026, 12, 15, 2, 0, tzinfo=dt.UTC))
            self.assertEqual(len(self.scheduled), 2)

        asyncio.run(run())


    def test_empty_data_after_a_successful_refresh_is_unknown_not_restored(self):
        sensor_module = importlib.import_module("custom_components.bwt_best_water_home.sensor")
        from custom_components.bwt_best_water_home.api import BwtDataPoint, BwtDeviceStats

        runtime = self._runtime()
        entry = types.SimpleNamespace(entry_id="e", title="Perla")
        daily = sensor_module.BwtDailyWaterSensor(runtime, entry)
        self._restore(daily, value=120.0)
        self.assertEqual(daily.native_value, 120.0)

        runtime.last_success = dt.datetime(2026, 12, 26, 2, 0, tzinfo=dt.UTC)
        runtime.last_stats = BwtDeviceStats("Litre", [BwtDataPoint(dt.datetime(2026, 12, 25, tzinfo=dt.UTC), 250.0)], "Gram", [])
        self.assertEqual(daily.native_value, 250.0)

        runtime.last_stats = BwtDeviceStats("Litre", [], "Gram", [])
        self.assertIsNone(daily.native_value)


    def test_status_keeps_restored_values_until_a_status_query_succeeds(self):
        sensor_module = importlib.import_module("custom_components.bwt_best_water_home.sensor")

        runtime = self._runtime()
        entry = types.SimpleNamespace(entry_id="e", title="Perla")
        status = sensor_module.BwtStatusSensor(runtime, entry, sensor_module.STATUS_SENSORS[0])
        self._restore(status, value="Ok", attributes={"title": "Fine"})

        # Restart, then a refresh where water succeeds but the status query fails.
        runtime.last_success = dt.datetime(2026, 12, 26, 2, 0, tzinfo=dt.UTC)
        self.assertEqual(status.native_value, "Ok")
        self.assertEqual(status.extra_state_attributes["title"], "Fine")

        # Once a status query has succeeded, missing status data is unknown.
        runtime.last_status_success = dt.datetime(2026, 12, 26, 2, 0, tzinfo=dt.UTC)
        self.assertIsNone(status.native_value)
        self.assertIsNone(status.extra_state_attributes)

    def _setup(self, runtime, entry_data=None):
        sensor_module = importlib.import_module("custom_components.bwt_best_water_home.sensor")
        added, listeners = [], []
        runtime.add_refresh_listener = lambda listener: listeners.append(listener) or (lambda: None)
        entry = types.SimpleNamespace(entry_id="e", title="Perla", data=entry_data or {}, async_on_unload=lambda f: None)
        hass = types.SimpleNamespace(data={"bwt_best_water_home": {"e": runtime}})
        asyncio.run(sensor_module.async_setup_entry(hass, entry, lambda entities: added.extend(entities)))
        return sensor_module, added, listeners

    def test_status_sensors_only_for_skyline(self):
        runtime = self._runtime(shadow_type=None, time_zone="UTC", cron_schedule="0 2 * * *")
        sensor_module, added, listeners = self._setup(runtime)
        self.assertFalse(any(isinstance(e, sensor_module.BwtStatusSensor) for e in added))

        runtime.shadow_type = "PerlaShadow"
        listeners[0]()
        self.assertFalse(any(isinstance(e, sensor_module.BwtStatusSensor) for e in added))

        self.assertFalse(any(isinstance(e, sensor_module.BwtWaterTotalHourlySensor) for e in added))
        runtime.shadow_type = "SkylineShadow"
        listeners[0]()
        listeners[0]()
        self.assertEqual(sum(isinstance(e, sensor_module.BwtWaterTotalHourlySensor) for e in added), 1)
        status = [e for e in added if isinstance(e, sensor_module.BwtStatusSensor)]
        self.assertEqual(len(status), len(sensor_module.STATUS_SENSORS))

    def test_status_sensors_added_at_setup_when_skyline_was_saved(self):
        runtime = self._runtime(shadow_type="SkylineShadow", time_zone="UTC", cron_schedule="0 2 * * *")
        sensor_module, added, _ = self._setup(runtime)
        status = [e for e in added if isinstance(e, sensor_module.BwtStatusSensor)]
        self.assertEqual(len(status), len(sensor_module.STATUS_SENSORS))


if __name__ == "__main__":
    unittest.main()
