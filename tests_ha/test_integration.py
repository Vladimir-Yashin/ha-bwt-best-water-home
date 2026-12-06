from __future__ import annotations

import datetime as dt
from unittest.mock import patch

import pytest
from homeassistant import config_entries
from homeassistant.core import State
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.data_entry_flow import FlowManagerIndexView
from homeassistant.util import dt as dt_util

from custom_components.bwt_best_water_home.const import DOMAIN

from conftest import PRODUCT_ID

try:
    from pytest_homeassistant.common import (
        MockConfigEntry,
        async_fire_time_changed,
        mock_restore_cache,
        mock_restore_cache_with_extra_data,
    )
except ModuleNotFoundError:  # Home Assistant before 2026.11 needs the older plugin.
    from pytest_homeassistant_custom_component.common import (
        MockConfigEntry,
        async_fire_time_changed,
        mock_restore_cache,
        mock_restore_cache_with_extra_data,
    )


# Noon, so that yesterday's bucket is always old enough to be counted.
pytestmark = pytest.mark.freeze_time("2026-06-15 12:00:00+00:00")


def _entry(hass, *, legacy=False) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Softener",
        unique_id=PRODUCT_ID,
        data={
            "access_token": "token",
            "customer_id": "customer-1",
            "product_instance_id": PRODUCT_ID,
            **({} if legacy else {"shadow_type": "SkylineShadow"}),
            "time_zone": "UTC",
        },
    )
    entry.add_to_hass(hass)
    return entry


def _state(hass, entry, platform: str, suffix: str) -> State:
    entity_id = er.async_get(hass).async_get_entity_id(platform, DOMAIN, f"{entry.entry_id}_{suffix}")
    assert entity_id, f"{platform} {suffix} was not created"
    return hass.states.get(entity_id)


async def _setup(hass, entry) -> None:
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def _press_refresh(hass, entry) -> None:
    button = _state(hass, entry, "button", "force_data_polling")
    await hass.services.async_call("button", "press", {"entity_id": button.entity_id}, blocking=True)
    await hass.async_block_till_done()


async def _fire_next_day(hass) -> None:
    async_fire_time_changed(hass, dt_util.utcnow() + dt.timedelta(days=1, minutes=1))
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_setup_waits_for_a_refresh_then_shows_data(hass, bwt_cloud):
    entry = _entry(hass)
    await _setup(hass, entry)

    assert bwt_cloud == []  # no cloud call at startup
    assert _state(hass, entry, "sensor", "status").state == "unknown"

    await _press_refresh(hass, entry)

    total = _state(hass, entry, "sensor", "water_total")
    assert float(total.state) == 0.6  # three finished days
    assert total.attributes["device_class"] == "water"
    assert total.attributes["state_class"] == "total_increasing"
    assert total.attributes["unit_of_measurement"] == "m\u00b3"
    # The daily sensors show yesterday, never today's partial value.
    assert float(_state(hass, entry, "sensor", "daily_water").state) == 300
    assert float(_state(hass, entry, "sensor", "daily_salt").state) == 30
    assert _state(hass, entry, "sensor", "status").state == "Ok"
    assert float(_state(hass, entry, "sensor", "hardness_in").state) == 30


async def test_upgrade_from_1_0_0_preserves_consumption_sensors(hass, bwt_cloud):
    entry = _entry(hass, legacy=True)
    # 1.0.0 saved a RestoreEntity checkpoint only for water_total. The
    # daily readings below are the last recorded states before the upgrade.
    saved = {
        "water_total": ("softener_water_total", 1.428, "m³", "water", "total_increasing"),
        "daily_water": ("softener_daily_water_consumption", 300, "L", "water", "total"),
        "daily_salt": ("softener_daily_salt_consumption", 30, "g", "weight", "measurement"),
    }
    for suffix, (object_id, *_) in saved.items():
        er.async_get(hass).async_get_or_create(
            "sensor", DOMAIN, f"{entry.entry_id}_{suffix}", suggested_object_id=object_id, config_entry=entry,
        )
    mock_restore_cache(hass, [State("sensor.softener_water_total", "1.428", {
        "total_l": 1428, "last_processed": "2026-06-14T00:00:00+00:00",
    })])
    await _setup(hass, entry)
    assert float(_state(hass, entry, "sensor", "water_total").state) == 1.428

    await _press_refresh(hass, entry)

    for suffix, (object_id, value, unit, device_class, state_class) in saved.items():
        state = _state(hass, entry, "sensor", suffix)
        assert state.entity_id == f"sensor.{object_id}"
        assert float(state.state) == value
        assert state.attributes["unit_of_measurement"] == unit
        assert state.attributes["device_class"] == device_class
        assert state.attributes["state_class"] == state_class

    meter = _state(hass, entry, "sensor", "water_total_hourly")
    assert float(meter.state) == 650  # Independent baseline of 600 L plus 50 L today.
    assert meter.attributes["unit_of_measurement"] == "L"
    assert meter.attributes["device_class"] == "water"
    assert meter.attributes["state_class"] == "total_increasing"
    assert bwt_cloud.count("SkylineStats") == 1


async def test_only_new_meter_changes_when_today_arrives(hass, bwt_cloud, today_usage):
    entry = _entry(hass)
    await _setup(hass, entry)
    for water, salt, expected in [(None, None, 600), (50, 0, 650), (75, 5, 675)]:
        today_usage.update(water=water, salt=salt)
        await _press_refresh(hass, entry)
        assert float(_state(hass, entry, "sensor", "water_total").state) == 0.6
        assert float(_state(hass, entry, "sensor", "daily_water").state) == 300
        assert float(_state(hass, entry, "sensor", "daily_salt").state) == 30
        assert float(_state(hass, entry, "sensor", "water_total_hourly").state) == expected


async def test_total_saved_before_a_restart_is_kept(hass, bwt_cloud):
    last_processed = (dt.datetime.now(dt.UTC) - dt.timedelta(days=10)).isoformat()
    mock_restore_cache_with_extra_data(hass, [
        (
            State("sensor.softener_water_total", "1.5", {"total_l": 1500.0, "last_processed": last_processed}),
            {"native_value": 1.5, "native_unit_of_measurement": "m³"},
        ),
        (
            State("sensor.softener_water_total_hourly", "980", {
                "total_l": 900, "last_processed": "2026-06-14T00:00:00+00:00",
            }),
            {"native_value": 980, "native_unit_of_measurement": "L"},
        ),
    ])
    entry = _entry(hass)
    await _setup(hass, entry)

    assert float(_state(hass, entry, "sensor", "water_total").state) == 1.5
    assert float(_state(hass, entry, "sensor", "water_total_hourly").state) == 980

    await _press_refresh(hass, entry)

    assert float(_state(hass, entry, "sensor", "water_total").state) == 2.1
    # Today's reading dropped from 80 L to 50 L while HA was offline.
    assert float(_state(hass, entry, "sensor", "water_total_hourly").state) == 980


async def test_schedule_polls_until_the_entry_is_unloaded(hass, bwt_cloud):
    entry = _entry(hass)
    await _setup(hass, entry)

    await _fire_next_day(hass)
    assert "SkylineStats" in bwt_cloud

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.entry_id not in hass.data[DOMAIN]
    bwt_cloud.clear()

    await _fire_next_day(hass)
    await _fire_next_day(hass)
    assert bwt_cloud == []


def _assert_form_renders(manager, result) -> None:
    """The frontend needs the schema serialized; custom validators break that."""
    assert result["type"] is FlowResultType.FORM
    FlowManagerIndexView(manager)._prepare_result_json(result)


async def test_config_and_options_flows(hass, bwt_cloud):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    _assert_form_renders(hass.config_entries.flow, result)

    tokens = {"access_token": "token", "refresh_token": "refresh", "expires_in": 3600}
    with patch(
        "custom_components.bwt_best_water_home.config_flow.exchange_bwt_authorization_code_sync",
        return_value=tokens,
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"callback_url": "code", "time_zone": "Europe/Brussels"}
        )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert entry.state is config_entries.ConfigEntryState.LOADED

    result = await hass.config_entries.options.async_init(entry.entry_id)
    _assert_form_renders(hass.config_entries.options, result)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"cron_schedule": "nope", "time_zone": "UTC"}
    )
    assert result["errors"] == {"cron_schedule": "invalid_cron"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"cron_schedule": "0 */6 * * *", "time_zone": "UTC"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
