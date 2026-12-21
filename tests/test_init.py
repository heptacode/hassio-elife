"""Tests for setup, polling and migration."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock

from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.elife.api_client import ELifeAuthError
from custom_components.elife.const import (
    CONF_AC_UIDS,
    CONF_HEAT_UIDS,
    CONF_LIGHT_UIDS,
    DOMAIN,
)

from .conftest import YAML_CONFIG, fake_request


def _entry(**kwargs) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id=YAML_CONFIG["username"],
        data=kwargs.pop("data", YAML_CONFIG),
        version=kwargs.pop("version", 2),
        **kwargs,
    )


async def test_setup_creates_entities(hass: HomeAssistant, mock_api: AsyncMock) -> None:
    entry = _entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED

    registry = er.async_get(hass)
    ids = {
        e.unique_id for e in er.async_entries_for_config_entry(registry, entry.entry_id)
    }
    eid = entry.entry_id
    assert {
        f"{eid}_ac_ac-a",
        f"{eid}_ac_ac-b",
        f"{eid}_light_li-a",
        f"{eid}_heat_he-a",
        f"{eid}_vent",
        f"{eid}_elevator",
        f"{eid}_outdoor_temp",
    } <= ids

    ac = hass.states.get("climate.e_life_ac_0")
    assert ac is not None
    assert ac.state == "cool"
    assert ac.attributes["current_temperature"] == 27
    assert hass.states.get("sensor.e_life_outdoor_temperature").state == "3.5"
    assert hass.states.get("sensor.e_life_last_visitor_type").state == "call"
    # "close" = locked; the lock device class reports locked as "off".
    assert hass.states.get("binary_sensor.e_life_door_lock").state == "off"
    assert hass.states.get("sensor.e_life_door_lock_battery").state == "30.0"


async def test_unavailable_when_device_fails(
    hass: HomeAssistant, mock_api: AsyncMock
) -> None:
    async def failing(self, path, payload, **kwargs):
        if payload.get("uid") == "ac-b":
            raise RuntimeError("boom")
        return await fake_request(self, path, payload)

    mock_api.side_effect = failing
    entry = _entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("climate.e_life_ac_0").state == "cool"
    assert hass.states.get("climate.e_life_ac_1").state == "unavailable"


async def test_auth_error_starts_reauth(
    hass: HomeAssistant, mock_api: AsyncMock
) -> None:
    mock_api.side_effect = ELifeAuthError("expired")
    entry = _entry()
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert any(f["context"]["source"] == SOURCE_REAUTH for f in flows)


async def test_migrate_v1(hass: HomeAssistant, mock_api: AsyncMock) -> None:
    data = dict(YAML_CONFIG)
    for key in (CONF_AC_UIDS, CONF_LIGHT_UIDS, CONF_HEAT_UIDS):
        data[key] = json.dumps(data[key])
    entry = _entry(data=data, version=1)
    entry.add_to_hass(hass)

    registry = er.async_get(hass)
    old_ac = registry.async_get_or_create(
        "climate", DOMAIN, "elife_ac_1", config_entry=entry, suggested_object_id="my_ac"
    )
    old_temp = registry.async_get_or_create(
        "sensor", DOMAIN, "elife_outdoor_temp", config_entry=entry
    )

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.version == 2
    assert entry.data[CONF_AC_UIDS] == ["ac-a", "ac-b"]
    assert registry.async_get(old_ac.entity_id).unique_id == f"{entry.entry_id}_ac_ac-b"
    assert (
        registry.async_get(old_temp.entity_id).unique_id
        == f"{entry.entry_id}_outdoor_temp"
    )
    assert hass.states.get("climate.my_ac").state == "cool"


async def test_door_lock_optional(hass: HomeAssistant, mock_api: AsyncMock) -> None:
    data = {k: v for k, v in YAML_CONFIG.items() if k != "door_lock_uid"}
    entry = _entry(data=data)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.e_life_door_lock") is None
    assert hass.states.get("sensor.e_life_door_lock_battery") is None
    assert not any(
        c.args[2].get("type") == "smartdoor" for c in mock_api.call_args_list
    )


async def test_monitoring_without_data_is_logged(
    hass: HomeAssistant, mock_api: AsyncMock, caplog
) -> None:
    async def weather_error(self, path, payload, **kwargs):
        if path == "main/weatherInfo.ajax":
            return {"result": "fail", "message": "점검 중"}
        return await fake_request(self, path, payload)

    mock_api.side_effect = weather_error
    entry = _entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.e_life_outdoor_temperature").state == "unavailable"
    assert hass.states.get("sensor.e_life_last_visitor_type").state == "call"
    assert "climate_outdoor response has no data" in caplog.text
    assert "점검 중" in caplog.text
