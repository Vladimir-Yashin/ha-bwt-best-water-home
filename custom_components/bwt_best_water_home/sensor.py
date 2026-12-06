from __future__ import annotations

from dataclasses import dataclass
import datetime as dt
import logging
from typing import Any, Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from homeassistant.components.sensor import RestoreSensor, SensorDeviceClass, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory, UnitOfMass, UnitOfPressure, UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_point_in_time
from homeassistant.util import dt as dt_util

from .accumulator import WaterAccumulator
from .api import BwtSkylineStatus
from .const import DOMAIN
from .cron_schedule import next_cron_time

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    runtime = hass.data[DOMAIN][entry.entry_id]
    entities = [
        BwtWaterTotalSensor(runtime, entry),
        BwtDailyWaterSensor(runtime, entry),
        BwtDailySaltSensor(runtime, entry),
        BwtLastRefreshSensor(runtime, entry),
    ]
    async_add_entities(entities)

    skyline_added = False

    def _add_skyline_sensors() -> None:
        # These sensors require SkylineShadow; the type is known from the saved
        # entry, or else after the first successful refresh.
        nonlocal skyline_added
        if skyline_added or runtime.shadow_type != "SkylineShadow":
            return
        skyline_added = True
        skyline_sensors = [
            BwtWaterTotalHourlySensor(runtime, entry),
            *(BwtStatusSensor(runtime, entry, description) for description in STATUS_SENSORS),
        ]
        entities.extend(skyline_sensors)
        async_add_entities(skyline_sensors)

    _add_skyline_sensors()

    remove_scheduled_refresh = None

    async def _scheduled_refresh(now):
        nonlocal remove_scheduled_refresh
        try:
            await runtime.async_refresh_and_notify()
        except Exception:  # noqa: BLE001
            # Sensors keep their last values; a failed poll must not end the schedule.
            _LOGGER.warning("BWT scheduled refresh failed", exc_info=True)
        finally:
            remove_scheduled_refresh = _schedule_next_refresh(now)

    def _schedule_next_refresh(now=None):
        if now is None:
            now = dt_util.now()
        try:
            schedule_now = now.astimezone(ZoneInfo(runtime.time_zone))
        except ZoneInfoNotFoundError:
            schedule_now = now
        next_run = next_cron_time(runtime.cron_schedule, schedule_now)
        return async_track_point_in_time(hass, _scheduled_refresh, next_run)

    def _write_entity_states() -> None:
        _add_skyline_sensors()
        for entity in entities:
            if entity.hass is not None:
                entity.async_write_ha_state()

    remove_scheduled_refresh = _schedule_next_refresh()
    remove_refresh_listener = runtime.add_refresh_listener(_write_entity_states)
    entry.async_on_unload(lambda: remove_scheduled_refresh and remove_scheduled_refresh())
    entry.async_on_unload(remove_refresh_listener)


class BwtBaseSensor(RestoreSensor):
    """Shows the state saved before the restart until the first successful refresh, then live data."""

    _attr_has_entity_name = True

    def __init__(self, runtime, entry: ConfigEntry, suffix: str) -> None:
        self.runtime = runtime
        self.entry = entry
        self._attr_device_info = {
            "identifiers": {(DOMAIN, runtime.product_id or entry.entry_id)},
            "name": runtime.product_name or entry.title,
            "manufacturer": "BWT",
            "model": "My Perla / Skyline",
        }
        self._attr_unique_id = f"{entry.entry_id}_{suffix}"
        self._restored_value = None
        self._restored_unit = None
        self._restored_attributes = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (data := await self.async_get_last_sensor_data()) is not None:
            self._restored_value = data.native_value
            self._restored_unit = data.native_unit_of_measurement
        if (state := await self.async_get_last_state()) is not None:
            self._restored_attributes = self._restore_attributes(dict(state.attributes))

    def _restore_attributes(self, attributes: dict[str, Any]) -> dict[str, Any] | None:
        return None

    def _has_live_data(self) -> bool:
        raise NotImplementedError

    def _live_value(self):
        raise NotImplementedError

    def _live_unit(self):
        return getattr(self, "_attr_native_unit_of_measurement", None)

    def _live_attributes(self) -> dict[str, Any] | None:
        return None

    def _refreshed(self) -> bool:
        return self.runtime.last_success is not None

    def _show_restored(self) -> bool:
        # After a successful refresh, missing data means unknown, never an older saved value.
        return not self._has_live_data() and not self._refreshed()

    @property
    def native_value(self):
        if self._has_live_data():
            return self._live_value()
        return self._restored_value if self._show_restored() else None

    @property
    def native_unit_of_measurement(self):
        if self._show_restored():
            return self._restored_unit or self._live_unit()
        return self._live_unit()

    @property
    def extra_state_attributes(self):
        if self._has_live_data():
            return self._live_attributes()
        return self._restored_attributes if self._show_restored() else None


class BwtWaterTotalSensor(BwtBaseSensor):
    _attr_name = "Water total"
    _attr_device_class = SensorDeviceClass.WATER
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_native_unit_of_measurement = UnitOfVolume.CUBIC_METERS

    def __init__(self, runtime, entry: ConfigEntry) -> None:
        super().__init__(runtime, entry, "water_total")
        self.accumulator = WaterAccumulator()

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if self._restored_attributes:
            self.accumulator = WaterAccumulator.from_state(self._restored_attributes)

    def _restore_attributes(self, attributes):
        return {key: attributes.get(key) for key in ("total_l", "last_processed")}

    # The accumulator is the source of truth and survives restarts through the
    # state attributes, so this sensor always has a value to show.
    def _has_live_data(self) -> bool:
        return True

    def _live_value(self):
        stats = self.runtime.last_stats
        if stats is not None:
            self.accumulator.update_from_daily_litre_points(stats.water_points, now=dt.datetime.now(dt.UTC))
        if stats is None and self.accumulator.last_processed is None and not self.accumulator.total_l:
            return None
        return round(self.accumulator.total_l / 1000.0, 6)

    def _live_attributes(self):
        state = self.accumulator.as_state()
        return {
            "total_l": state.total_l,
            "last_processed": state.last_processed.isoformat() if state.last_processed else None,
            "source": "BWT/AIDU app daily bucket accumulator",
            "warning": "Derived from BWT softener bucketed consumption; not a direct main water meter.",
        }


class BwtWaterTotalHourlySensor(BwtBaseSensor):
    """Cumulative Skyline water in litres, with an independent checkpoint."""

    _attr_name = "Water total (hourly)"
    _attr_device_class = SensorDeviceClass.WATER
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_native_unit_of_measurement = UnitOfVolume.LITERS

    def __init__(self, runtime, entry: ConfigEntry) -> None:
        super().__init__(runtime, entry, "water_total_hourly")
        self.accumulator = WaterAccumulator()
        self._meter_l = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.accumulator = WaterAccumulator.from_state(self._restored_attributes)
        self._meter_l = self._restored_value

    def _restore_attributes(self, attributes):
        return {key: attributes.get(key) for key in ("total_l", "last_processed")}

    def _has_live_data(self) -> bool:
        return self.runtime.last_stats is not None

    def _live_value(self):
        stats = self.runtime.last_stats
        if not stats.water_points and stats.water_today is None:
            return self._meter_l
        closed = self.accumulator.update_from_daily_litre_points(stats.water_points, now=stats.until_date)
        # Yesterday can still receive late readings. Include it provisionally
        # until the accumulator's 25-hour grace period has elapsed.
        pending = {
            p.date: p.value for p in stats.water_points
            if closed.last_processed is None or p.date > closed.last_processed
        }
        if stats.water_today is not None:
            pending[stats.water_today.date] = stats.water_today.value
        # A downward correction must not look like a meter reset in Energy.
        self._meter_l = max(self._meter_l or 0, closed.total_l + sum(pending.values()))
        return self._meter_l

    def _live_attributes(self):
        last = self.accumulator.last_processed
        return {
            "total_l": self.accumulator.total_l,
            "last_processed": last.isoformat() if last else None,
        }


class BwtDailyWaterSensor(BwtBaseSensor):
    _attr_name = "Daily water consumption"
    _attr_device_class = SensorDeviceClass.WATER
    _attr_state_class = SensorStateClass.TOTAL
    _attr_native_unit_of_measurement = UnitOfVolume.LITERS

    def __init__(self, runtime, entry: ConfigEntry) -> None:
        super().__init__(runtime, entry, "daily_water")

    def _has_live_data(self) -> bool:
        stats = self.runtime.last_stats
        return bool(stats and stats.water_points)

    def _live_value(self):
        return self.runtime.last_stats.water_points[-1].value


class BwtDailySaltSensor(BwtBaseSensor):
    _attr_name = "Daily salt consumption"
    _attr_device_class = SensorDeviceClass.WEIGHT
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, runtime, entry: ConfigEntry) -> None:
        super().__init__(runtime, entry, "daily_salt")

    def _has_live_data(self) -> bool:
        stats = self.runtime.last_stats
        return bool(stats and stats.salt_points)

    def _live_value(self):
        return self.runtime.last_stats.salt_points[-1].value

    def _live_unit(self):
        unit = (self.runtime.last_stats.salt_unit or "").lower() if self.runtime.last_stats else ""
        if unit in ("kilogram", "kilograms", "kg"):
            return UnitOfMass.KILOGRAMS
        return UnitOfMass.GRAMS


class BwtLastRefreshSensor(BwtBaseSensor):
    _attr_name = "Last successful refresh"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, runtime, entry: ConfigEntry) -> None:
        super().__init__(runtime, entry, "last_successful_refresh")
        self._attr_entity_category = EntityCategory.DIAGNOSTIC

    def _has_live_data(self) -> bool:
        return self.runtime.last_success is not None

    def _live_value(self):
        return self.runtime.last_success


_HARDNESS_UNITS = {"FrenchHardness": "°fH", "GermanHardness": "°dH"}


def _hardness_unit(status) -> str | None:
    return _HARDNESS_UNITS.get(status.hardness_unit, status.hardness_unit)


@dataclass(frozen=True)
class StatusSensorDescription:
    key: str
    name: str
    value: Callable[[Any], Any]
    unit: str | Callable[[Any], str | None] | None = None
    device_class: str | None = None
    state_class: str | None = None
    diagnostic: bool = False
    attributes: Callable[[Any], dict[str, Any]] | None = None


# Hardness, capacity and pressure are installer settings from the device
# configuration, not live measurements.
STATUS_SENSORS = (
    StatusSensorDescription(
        "status", "Status", lambda s: s.product_status,
        attributes=lambda s: {
            "title": s.state_title,
            "description": s.state_description,
            "event": s.state_event,
            "open_notifications": list(s.open_notifications),
            "open_notification_count": len(s.open_notifications),
            "standby_mode_active": s.standby_mode_active,
        },
    ),
    StatusSensorDescription(
        "hardness_in", "Water hardness in", lambda s: s.hardness_in,
        unit=_hardness_unit, state_class=SensorStateClass.MEASUREMENT, diagnostic=True,
    ),
    StatusSensorDescription(
        "hardness_out", "Water hardness out", lambda s: s.hardness_out,
        unit=_hardness_unit, state_class=SensorStateClass.MEASUREMENT, diagnostic=True,
    ),
    StatusSensorDescription(
        "softening_capacity", "Softening capacity", lambda s: s.capacity_l,
        unit=UnitOfVolume.LITERS, device_class=SensorDeviceClass.VOLUME, diagnostic=True,
        attributes=lambda s: {"resin_volume_l": s.resin_volume_l, "tank_capacity_l": s.tank_capacity_l},
    ),
    StatusSensorDescription(
        "regeneration_start", "Regeneration start time", lambda s: s.regeneration_start, diagnostic=True,
    ),
    StatusSensorDescription(
        "pressure_setting", "Water pressure setting", lambda s: s.pressure_bar,
        unit=UnitOfPressure.BAR, device_class=SensorDeviceClass.PRESSURE, diagnostic=True,
    ),
    StatusSensorDescription(
        "last_routine_maintenance", "Last routine maintenance", lambda s: s.last_routine_maintenance,
        device_class=SensorDeviceClass.TIMESTAMP,
    ),
    StatusSensorDescription(
        "last_expert_maintenance", "Last expert maintenance", lambda s: s.last_expert_maintenance,
        device_class=SensorDeviceClass.TIMESTAMP,
    ),
)


class BwtStatusSensor(BwtBaseSensor):
    def __init__(self, runtime, entry: ConfigEntry, description: StatusSensorDescription) -> None:
        super().__init__(runtime, entry, description.key)
        self.description = description
        self._attr_name = description.name
        self._attr_device_class = description.device_class
        self._attr_state_class = description.state_class
        if description.diagnostic:
            self._attr_entity_category = EntityCategory.DIAGNOSTIC

    def _restore_attributes(self, attributes):
        if self.description.attributes is None:
            return None
        keys = self.description.attributes(BwtSkylineStatus())
        return {key: attributes.get(key) for key in keys}

    # Status comes from its own query, so keep the restored values until that query succeeds.
    def _refreshed(self) -> bool:
        return self.runtime.last_status_success is not None

    def _has_live_data(self) -> bool:
        return self.runtime.last_status is not None

    def _live_value(self):
        return self.description.value(self.runtime.last_status)

    def _live_unit(self):
        unit = self.description.unit
        if not callable(unit):
            return unit
        return unit(self.runtime.last_status) if self.runtime.last_status is not None else None

    def _live_attributes(self):
        if self.description.attributes is None:
            return None
        return self.description.attributes(self.runtime.last_status)
