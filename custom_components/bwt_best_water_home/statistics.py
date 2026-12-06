"""Import BWT hourly deltas at their original timestamps, independently of sensors."""
from __future__ import annotations

import datetime as dt
import math
from typing import Any

from .api import BwtDataPoint, BwtDeviceStats
from .const import DOMAIN


def _unit_factor(unit: str | None, metric: str) -> float:
    """Normalize water to m³ and salt to kg; never guess an unknown unit."""
    unit = (unit or "").lower()
    if metric == "water":
        if unit in ("litre", "litres", "liter", "liters", "l"):
            return 0.001
        if unit in ("cubicmeter", "cubicmetre", "m³", "m3"):
            return 1.0
    elif metric == "salt":
        if unit in ("gram", "grams", "g"):
            return 0.001
        if unit in ("kilogram", "kilograms", "kg"):
            return 1.0
    raise ValueError(f"Unsupported BWT {metric} unit: {unit!r}")


def hourly_statistics(
    points: list[BwtDataPoint],
    previous: list[dict[str, Any]],
    *,
    factor: float,
    now: dt.datetime,
) -> list[dict[str, Any]]:
    """Rebuild overlapping hourly sums, including late corrections.

    Recorder's state stores each hour's consumption; sum stores the running
    total. Read 49 previous rows for the API's 48-hour window so we retain a
    baseline before the overlap, including after a restart. Missing API points
    preserve already recorded values rather than overwriting them with zero.
    """
    closed_before = now.astimezone(dt.UTC).replace(minute=0, second=0, microsecond=0)
    incoming: dict[dt.datetime, float] = {}
    for point in points:
        if point.date.tzinfo is None:
            raise ValueError("BWT hourly timestamp must include a time zone")
        timestamp = point.date.astimezone(dt.UTC)
        if timestamp >= closed_before:
            continue
        if timestamp.minute or timestamp.second or timestamp.microsecond:
            raise ValueError("BWT hourly timestamp must be at the start of an hour")
        if timestamp < closed_before - dt.timedelta(hours=48):
            raise ValueError("BWT hourly point is outside the 48-hour window")
        if not math.isfinite(point.value) or point.value < 0:
            raise ValueError("BWT consumption must be finite and nonnegative")
        value = point.value * factor
        if timestamp in incoming and incoming[timestamp] != value:
            raise ValueError("Conflicting BWT values for the same hour")
        incoming[timestamp] = value
    if not incoming:
        return []

    first = min(incoming)
    total = 0.0
    merged = {}
    for row in sorted(previous, key=lambda row: row["start"]):
        timestamp = dt.datetime.fromtimestamp(row["start"], dt.UTC)
        if timestamp < first:
            total = row["sum"]
        elif timestamp < closed_before:
            if timestamp == first:
                total = row["sum"] - row["state"]
            merged[timestamp] = row["state"]
    merged.update(incoming)
    result = []
    for timestamp, value in sorted(merged.items()):
        total += value
        result.append({"start": timestamp, "state": value, "sum": round(total, 12)})
    return result


async def async_import_hourly_statistics(hass, entry, product_name: str, stats: BwtDeviceStats) -> None:
    """Keep separate water/salt statistics; leave existing entity history intact."""
    from homeassistant.components.recorder import get_instance
    from homeassistant.components.recorder.models import StatisticMeanType
    from homeassistant.components.recorder.statistics import async_add_external_statistics, get_last_statistics
    from homeassistant.util import slugify
    from homeassistant.util.unit_conversion import MassConverter, VolumeConverter

    # Keep the query's hour boundary even if a slow response crosses into the
    # next hour; otherwise its oldest valid bucket would appear too old.
    now = stats.until_date + dt.timedelta(milliseconds=1) if stats.until_date else dt.datetime.now(dt.UTC)
    for metric, points, unit, target_unit, unit_class in (
        ("water", stats.water_points, stats.water_unit, "m³", VolumeConverter.UNIT_CLASS),
        ("salt", stats.salt_points, stats.salt_unit, "kg", MassConverter.UNIT_CLASS),
    ):
        if not points:
            continue
        factor = _unit_factor(unit, metric)
        statistic_id = f"{DOMAIN}:{slugify(entry.entry_id)}_{metric}_consumption"
        previous = await get_instance(hass).async_add_executor_job(
            get_last_statistics, hass, 49, statistic_id, False, {"state", "sum"},
        )
        rows = hourly_statistics(points, previous.get(statistic_id, []), factor=factor, now=now)
        if rows:
            async_add_external_statistics(hass, {
                "statistic_id": statistic_id,
                "source": DOMAIN,
                "name": f"{product_name} hourly {metric} consumption",
                "unit_of_measurement": target_unit,
                "unit_class": unit_class,
                "mean_type": StatisticMeanType.NONE,
                "has_sum": True,
            }, rows)
