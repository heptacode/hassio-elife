"""Tests for entity actions."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.elife.api_client import ELifeAPIError
from custom_components.elife.const import DOMAIN

from .conftest import YAML_CONFIG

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


async def test_ac_mode_change_sends_mode(hass: HomeAssistant, setup) -> None:
    with (
        patch(f"{CLIENT}.control_ac", AsyncMock()) as control,
        patch(f"{CLIENT}.set_ac_mode", AsyncMock()) as set_mode,
    ):
        await hass.services.async_call(
            "climate",
            "set_hvac_mode",
            {"entity_id": "climate.e_life_ac_0", "hvac_mode": "dry"},
            blocking=True,
        )
    control.assert_not_called()  # already on
    set_mode.assert_awaited_once_with("ac-a", "dry")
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


async def test_fan_percentage(hass: HomeAssistant, setup) -> None:
    with patch(f"{CLIENT}.control_vent", AsyncMock()) as control:
        await hass.services.async_call(
            "fan",
            "set_percentage",
            {"entity_id": "fan.e_life_vent", "percentage": 30},
            blocking=True,
        )
    control.assert_awaited_once_with("vent", "on", "low")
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

    with patch(f"{CLIENT}.control_heat", AsyncMock()) as control:
        await hass.services.async_call(
            "climate", "turn_off", {"entity_id": "climate.e_life_heat_0"}, blocking=True
        )
    control.assert_awaited_once_with("he-a")
    assert heat["control"] == "off"
    assert hass.states.get("climate.e_life_heat_0").state == "off"
