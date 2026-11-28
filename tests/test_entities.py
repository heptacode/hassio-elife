"""Tests for entity actions."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.elife.api_client import ELifeAPIError
from custom_components.elife.const import DOMAIN

from .conftest import SERVER, YAML_CONFIG, fake_request, sent_operations

CLIENT = "custom_components.elife.api_client.ELifeAPIClient"


@pytest.fixture
async def setup(hass: HomeAssistant, mock_api: AsyncMock) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id="user", data=YAML_CONFIG, version=2
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_ac_mode_change_sends_mode(
    hass: HomeAssistant, setup, mock_api: AsyncMock
) -> None:
    await hass.services.async_call(
        "climate",
        "set_hvac_mode",
        {"entity_id": "climate.e_life_ac_0", "hvac_mode": "dry"},
        blocking=True,
    )
    # Already on, so only the mode is sent.
    assert sent_operations(mock_api, "aircon") == [{"mode": "dry"}]
    assert hass.states.get("climate.e_life_ac_0").state == "dry"


async def test_light_error_raises(hass: HomeAssistant, setup) -> None:
    with (
        patch(f"{CLIENT}.control_light", AsyncMock(side_effect=ELifeAPIError("x"))),
        pytest.raises(HomeAssistantError),
    ):
        await hass.services.async_call(
            "light", "turn_on", {"entity_id": "light.e_life_light_0"}, blocking=True
        )
    assert hass.states.get("light.e_life_light_0").state == "off"


async def test_fan_percentage(hass: HomeAssistant, setup, mock_api: AsyncMock) -> None:
    await hass.services.async_call(
        "fan",
        "set_percentage",
        {"entity_id": "fan.e_life_vent", "percentage": 30},
        blocking=True,
    )
    assert sent_operations(mock_api, "vent") == [
        {"control": "on", "off_rsv_time": "0", "wind_speed": "low"}
    ]
    state = hass.states.get("fan.e_life_vent")
    assert state.state == "on"
    assert state.attributes["preset_mode"] == "low"


async def test_elevator(hass: HomeAssistant, setup) -> None:
    with patch(f"{CLIENT}.call_elevator", AsyncMock()) as call:
        await hass.services.async_call(
            "button",
            "press",
            {"entity_id": "button.e_life_elevator_call"},
            blocking=True,
        )
    call.assert_awaited_once_with("elev", "down")


async def test_clear_token_unknown_entry(hass: HomeAssistant, setup) -> None:
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "clear_token", {"entry_id": "nope"}, blocking=True
        )


async def test_heat_state_follows_control(hass: HomeAssistant, setup) -> None:
    coordinator = setup.runtime_data
    heat = coordinator.data["heat"][0]["data"]

    heat["control"] = "off"
    coordinator.async_set_updated_data(coordinator.data)
    assert hass.states.get("climate.e_life_heat_0").state == "off"

    heat["control"] = "on"
    coordinator.async_set_updated_data(coordinator.data)
    assert hass.states.get("climate.e_life_heat_0").state == "heat"


async def test_heat_turn_on_sends_control(
    hass: HomeAssistant, setup, mock_api: AsyncMock
) -> None:
    """Off to heat must send {"control": "on"}; the state comes from a re-read."""
    SERVER["heat"]["control"] = "off"
    await setup.runtime_data.async_refresh()
    assert hass.states.get("climate.e_life_heat_0").state == "off"

    mock_api.reset_mock()
    await hass.services.async_call(
        "climate",
        "set_hvac_mode",
        {"entity_id": "climate.e_life_heat_0", "hvac_mode": "heat"},
        blocking=True,
    )
    assert sent_operations(mock_api, "heat") == [{"control": "on"}]
    assert hass.states.get("climate.e_life_heat_0").state == "heat"

    await hass.services.async_call(
        "climate", "turn_off", {"entity_id": "climate.e_life_heat_0"}, blocking=True
    )
    assert sent_operations(mock_api, "heat")[-1] == {"control": "off"}
    assert hass.states.get("climate.e_life_heat_0").state == "off"


async def test_command_rereads_device_state(
    hass: HomeAssistant, setup, mock_api: AsyncMock
) -> None:
    """After a command the entity shows what the server reports, not a guess."""

    async def ignore_temp(self, path, payload, **kwargs):
        # The server accepts the command but keeps the old set_temp.
        if path == "device/control.ajax":
            return {"result": "ok"}
        return await fake_request(self, path, payload)

    mock_api.reset_mock()
    mock_api.side_effect = ignore_temp
    await hass.services.async_call(
        "climate",
        "set_temperature",
        {"entity_id": "climate.e_life_heat_0", "temperature": 25},
        blocking=True,
    )
    assert sent_operations(mock_api, "heat") == [{"set_temp": "25"}]
    status_reads = [
        c
        for c in mock_api.call_args_list
        if c.args[1] == "controls/device/status.ajax" and c.args[2]["uid"] == "he-a"
    ]
    assert len(status_reads) == 1
    assert status_reads[0].kwargs == {"priority": True}
    state = hass.states.get("climate.e_life_heat_0")
    assert state.attributes["temperature"] == 22
