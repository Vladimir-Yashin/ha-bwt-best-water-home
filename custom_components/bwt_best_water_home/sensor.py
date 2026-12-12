from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfVolume, UnitOfMass
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_point_in_time
from homeassistant.util import dt as dt_util
from homeassistant.helpers.restore_state import RestoreEntity

from .accumulator import WaterAccumulator
from .api import _zoneinfo_or_utc
from .const import DOMAIN
from .cron_schedule import next_cron_time


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    runtime = hass.data[DOMAIN][entry.entry_id]
    entities = [
        BwtWaterTotalSensor(runtime, entry),
        BwtDailyWaterSensor(runtime, entry),
        BwtDailySaltSensor(runtime, entry),
    ]
    async_add_entities(entities)

    remove_scheduled_refresh = None

    async def _scheduled_refresh(now):
        nonlocal remove_scheduled_refresh
        try:
            await runtime.async_refresh_and_notify()
        finally:
            # A transient network/auth error must not stop all future polling.
            remove_scheduled_refresh = _schedule_next_refresh()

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
        for entity in entities:
            if entity.hass is not None:
                entity.async_write_ha_state()

    remove_scheduled_refresh = _schedule_next_refresh()
    remove_refresh_listener = runtime.add_refresh_listener(_write_entity_states)
    entry.async_on_unload(lambda: remove_scheduled_refresh and remove_scheduled_refresh())
    entry.async_on_unload(remove_refresh_listener)


class BwtBaseSensor(SensorEntity):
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


class BwtWaterMeter(BwtBaseSensor, RestoreEntity):
    _attr_device_class = SensorDeviceClass.WATER
    _attr_state_class = SensorStateClass.TOTAL_INCREASING

    async def async_added_to_hass(self) -> None:
        if last_state := await self.async_get_last_state():
            self._restore_checkpoint(last_state.attributes)

    def _restore_checkpoint(self, attrs):
        restored = WaterAccumulator.from_state(attrs)
        current = self.runtime.water_accumulator
        if restored.last_processed and (
            current.last_processed is None or restored.last_processed > current.last_processed
        ):
            self.runtime.water_accumulator = restored

    def _closed_total(self, stats):
        now = dt.datetime.now(dt.UTC)
        points = stats.water_points
        if stats.includes_today:
            # Age the snapshot at fetch time. A cached partial day cannot become
            # final just because HA reads the entity again after midnight.
            now = stats.until_date or now
            zone = _zoneinfo_or_utc(stats.time_zone)
            today = now.astimezone(zone).date()
            points = [p for p in points if p.date.astimezone(zone).date() < today]
        return self.runtime.water_accumulator.update_from_daily_litre_points(points, now=now)

    @property
    def extra_state_attributes(self):
        state = self.runtime.water_accumulator.as_state()
        return {
            "total_l": state.total_l,
            "last_processed": state.last_processed.isoformat() if state.last_processed else None,
        }


class BwtWaterTotalSensor(BwtWaterMeter):
    _attr_name = "Water total"
    _attr_native_unit_of_measurement = UnitOfVolume.CUBIC_METERS

    def __init__(self, runtime, entry: ConfigEntry) -> None:
        super().__init__(runtime, entry, "water_total")

    @property
    def native_value(self):
        stats = self.runtime.last_stats
        if stats is None:
            return None
        return round(self._closed_total(stats).total_m3, 6)

    @property
    def extra_state_attributes(self):
        return {
            **super().extra_state_attributes,
            "source": "BWT/AIDU app daily bucket accumulator",
            "warning": "Derived from BWT softener bucketed consumption; not a direct main water meter.",
        }


class BwtDailyWaterSensor(BwtWaterMeter):
    _attr_name = "Daily water consumption"
    _attr_native_unit_of_measurement = UnitOfVolume.LITERS

    def __init__(self, runtime, entry: ConfigEntry) -> None:
        super().__init__(runtime, entry, "daily_water")
        self._meter_l = None

    def _restore_checkpoint(self, attrs):
        super()._restore_checkpoint(attrs)
        self._meter_l = attrs.get("meter_l")

    @property
    def native_value(self):
        stats = self.runtime.last_stats
        if not stats or not stats.water_points:
            return None
        closed = self._closed_total(stats)
        reading = closed.total_l
        if stats.includes_today:
            today = _daily_point(stats.water_points, stats)
            if today is None:
                return None
            # On a short DST day yesterday may be closed locally but less
            # than 24 hours old, so it is still outside the legacy checkpoint.
            pending = {
                p.date: p.value
                for p in stats.water_points
                if (closed.last_processed is None or p.date > closed.last_processed)
                and p.date <= today.date
            }
            reading += sum(pending.values())
        elif closed.last_processed is None:
            return None
        # A downward cloud correction must not look like a meter reset in HA.
        self._meter_l = max(self._meter_l or 0, reading)
        return self._meter_l

    @property
    def extra_state_attributes(self):
        stats = self.runtime.last_stats
        point = _daily_point(stats.water_points, stats) if stats else None
        return {
            **super().extra_state_attributes,
            "meter_l": self._meter_l,
            "period_start": point.date.isoformat() if point else None,
        }


class BwtDailySaltSensor(BwtBaseSensor):
    _attr_name = "Daily salt consumption"
    _attr_device_class = SensorDeviceClass.WEIGHT
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, runtime, entry: ConfigEntry) -> None:
        super().__init__(runtime, entry, "daily_salt")

    @property
    def native_unit_of_measurement(self):
        unit = (self.runtime.last_stats.salt_unit or "").lower() if self.runtime.last_stats else ""
        if unit in ("kilogram", "kilograms", "kg"):
            return UnitOfMass.KILOGRAMS
        return UnitOfMass.GRAMS

    @property
    def native_value(self):
        stats = self.runtime.last_stats
        if not stats or not stats.salt_points:
            return None
        point = _daily_point(stats.salt_points, stats)
        return point.value if point else None

    @property
    def extra_state_attributes(self):
        stats = self.runtime.last_stats
        point = _daily_point(stats.salt_points, stats) if stats else None
        return {"period_start": point.date.isoformat() if point else None}


def _daily_point(points, stats, *, now=None):
    """Select today's local bucket for Skyline, retaining Perla's closed-day behavior."""
    if stats.includes_today:
        zone = _zoneinfo_or_utc(stats.time_zone)
        today = (now or dt.datetime.now(dt.UTC)).astimezone(zone).date()
        points = [point for point in points if point.date.astimezone(zone).date() == today]
    return max(points, key=lambda point: point.date) if points else None
