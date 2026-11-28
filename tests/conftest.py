"""Shared fixtures for e-Life tests."""

from __future__ import annotations

from collections.abc import Generator
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from custom_components.elife.const import (
    CONF_AC_UIDS,
    CONF_DEVICE_UUID,
    CONF_DOOR_LOCK_UID,
    CONF_ELEVATOR_UID,
    CONF_HEAT_UIDS,
    CONF_LIGHT_UIDS,
    CONF_PASSWORD,
    CONF_USERNAME,
    CONF_VENT_UID,
)

YAML_CONFIG: dict[str, Any] = {
    CONF_USERNAME: "user",
    CONF_PASSWORD: "pass",
    CONF_DEVICE_UUID: "uuid",
    CONF_AC_UIDS: ["ac-a", "ac-b"],
    CONF_LIGHT_UIDS: ["li-a"],
    CONF_HEAT_UIDS: ["he-a"],
    CONF_VENT_UID: "vent",
    CONF_ELEVATOR_UID: "elev",
    CONF_DOOR_LOCK_UID: "door",
}

INITIAL_STATUS: dict[str, dict] = {
    "aircon": {"status": "on", "mode": "cool", "set_temp": "24", "current_temp": "27"},
    "light": {"status": "off"},
    "heat": {"control": "on", "mode": "heat", "set_temp": "22", "current_temp": "21"},
    "vent": {"status": "off"},
    "smartdoor": {"type": "smartdoor", "status": "close", "battery": "30"},
}

# Fake server state, reset for every test. Commands sent through the API
# client update it, so post-command status reads see the new state.
SERVER: dict[str, dict] = {}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Enable custom integrations in all tests."""


@pytest.fixture(autouse=True)
def reset_server() -> Generator[None]:
    SERVER.clear()
    SERVER.update({k: dict(v) for k, v in INITIAL_STATUS.items()})
    with patch("custom_components.elife.coordinator.CONFIRM_DELAY", 0):
        yield


async def fake_request(self: Any, path: str, payload: dict, **kwargs: Any) -> dict:
    if path == "controls/device/status.ajax":
        return {"data": dict(SERVER[payload["type"]])}
    if path == "device/control.ajax":
        state = SERVER[payload["type"]]
        for key, value in payload["operation"].items():
            # Heating reports on/off in "control", other devices in "status".
            is_status = key == "control" and payload["type"] != "heat"
            state["status" if is_status else key] = value
        return {"result": "ok"}
    if path == "main/weatherInfo.ajax":
        return {
            "data": {
                "weather": {"temp": "3.5"},
                "air": {"pm10value": "40", "pm25value": "20"},
            }
        }
    if payload.get("header", {}).get("type") == "visitor":
        return {
            "data": {
                "list": [
                    {
                        "reg_num": "2026-11-28 10:00",
                        "door_type": "front",
                        "call_type": "1",
                    }
                ]
            }
        }
    return {"data": {}}


def sent_operations(mock: AsyncMock, device_type: str) -> list[dict]:
    """Operations sent to device/control.ajax for one device type."""
    return [
        c.args[2]["operation"]
        for c in mock.call_args_list
        if c.args[1] == "device/control.ajax" and c.args[2]["type"] == device_type
    ]


@pytest.fixture
def mock_api() -> Generator[AsyncMock]:
    """Patch the HTTP layer of the API client."""
    with (
        patch(
            "custom_components.elife.api_client.ELifeAPIClient._request",
            autospec=True,
            side_effect=fake_request,
        ) as request,
        patch(
            "custom_components.elife.api_client.ELifeAPIClient.async_login",
            AsyncMock(),
        ),
    ):
        yield request
