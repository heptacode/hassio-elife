"""State sync between polling and commands."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.elife.const import DOMAIN

from .conftest import YAML_CONFIG, fake_request

CLIENT = "custom_components.elife.api_client.ELifeAPIClient"


async def test_poll_in_flight_does_not_revert_command(
    hass: HomeAssistant, mock_api: AsyncMock
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id="user", data=YAML_CONFIG, version=2
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("climate.e_life_heat_0").state == "heat"

    # A poll starts and reads the (old) "on" status, but is slow to finish.
    gate = asyncio.Event()

    async def slow(self, path, payload):
        result = await fake_request(self, path, payload)
        if payload.get("type") == "heat":
            await gate.wait()
        return result

    mock_api.side_effect = slow
    coordinator = entry.runtime_data
    refresh = hass.async_create_task(coordinator.async_refresh())
    await asyncio.sleep(0)

    # User turns the heating off while the poll is in flight.
    with patch(f"{CLIENT}.control_heat", AsyncMock()):
        await hass.services.async_call(
            "climate",
            "set_hvac_mode",
            {"entity_id": "climate.e_life_heat_0", "hvac_mode": "off"},
            blocking=True,
        )
    assert hass.states.get("climate.e_life_heat_0").state == "off"

    gate.set()
    await refresh
    await hass.async_block_till_done()
    assert hass.states.get("climate.e_life_heat_0").state == "off"

    # Once the grace period is over, the next poll reports the real state
    # (the fake server still says "on").
    mock_api.side_effect = fake_request
    with patch("custom_components.elife.coordinator.COMMAND_GRACE", 0):
        await coordinator.async_refresh()
        await hass.async_block_till_done()
    assert hass.states.get("climate.e_life_heat_0").state == "heat"
