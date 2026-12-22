"""Tests for the register_visitor_car action."""

from __future__ import annotations

from datetime import timedelta
from typing import Any
import unicodedata
from unittest.mock import AsyncMock

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
import voluptuous as vol

from custom_components.elife.api_client import ELifeAuthError, ELifeConnectionError
from custom_components.elife.const import (
    CONF_EV_ROOM_KEY,
    CONF_EV_USER_KEY,
    CONF_USERNAME,
    DOMAIN,
)

from .conftest import YAML_CONFIG, fake_request

PATH = "controls/visitorCarAdd.ajax"
KEYS = {CONF_EV_ROOM_KEY: "room", CONF_EV_USER_KEY: "user"}


async def _setup(hass: HomeAssistant, **data: Any) -> MockConfigEntry:
    config = {**YAML_CONFIG, **data}
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=config[CONF_USERNAME], data=config, version=2
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _respond(mock: AsyncMock, response: dict | Exception) -> None:
    async def request(self: Any, path: str, payload: dict, **kwargs: Any) -> dict:
        if path != PATH:
            return await fake_request(self, path, payload, **kwargs)
        if isinstance(response, Exception):
            raise response
        return response

    mock.side_effect = request


def _sent(mock: AsyncMock) -> list[dict]:
    return [c.args[2] for c in mock.call_args_list if c.args[1] == PATH]


async def _register(hass: HomeAssistant, **data: Any) -> dict:
    return await hass.services.async_call(
        DOMAIN,
        "register_visitor_car",
        {"car_number": "12가3456", **data},
        blocking=True,
        return_response=True,
    )


async def test_register(hass: HomeAssistant, mock_api: AsyncMock) -> None:
    await _setup(hass, **KEYS)
    _respond(mock_api, {"result": "ok"})
    tomorrow = (dt_util.now().date() + timedelta(days=1)).isoformat()

    result = await _register(
        hass,
        car_number=unicodedata.normalize("NFD", " 12가 3456 "),
        visit_date=tomorrow,
    )

    assert result == {
        "status": "ok",
        "car_number": "12가3456",
        "visit_date": tomorrow,
        "response": {"result": "ok"},
    }
    assert _sent(mock_api) == [
        {
            "header": {
                "category": "board",
                "type": "visitor_car_book_add",
                "command": "control_request",
            },
            "data": {
                "roomkey": "room",
                "userkey": "user",
                "car_num": "12가3456",
                "reg_date": tomorrow,
            },
        }
    ]


async def test_defaults_to_today_and_reports_unknown_response(
    hass: HomeAssistant, mock_api: AsyncMock
) -> None:
    await _setup(hass, **KEYS)
    _respond(mock_api, {"data": {}})
    result = await _register(hass)
    assert result["status"] == "unconfirmed"
    assert result["visit_date"] == dt_util.now().date().isoformat()


@pytest.mark.parametrize("car_number", ["", "3456", "12가345", "12가3456x"])
async def test_invalid_car_number(
    hass: HomeAssistant, mock_api: AsyncMock, car_number: str
) -> None:
    await _setup(hass, **KEYS)
    with pytest.raises(vol.Invalid):
        await _register(hass, car_number=car_number)
    assert not _sent(mock_api)


async def test_past_date(hass: HomeAssistant, mock_api: AsyncMock) -> None:
    await _setup(hass, **KEYS)
    yesterday = (dt_util.now().date() - timedelta(days=1)).isoformat()
    with pytest.raises(ServiceValidationError) as err:
        await _register(hass, visit_date=yesterday)
    assert err.value.translation_key == "visit_date_in_past"
    assert str(err.value) == f"The visit date {yesterday} is in the past"
    assert not _sent(mock_api)


async def test_keys_missing(hass: HomeAssistant, mock_api: AsyncMock) -> None:
    await _setup(hass)
    with pytest.raises(ServiceValidationError) as err:
        await _register(hass)
    assert err.value.translation_key == "visitor_car_keys_missing"
    assert not _sent(mock_api)


async def test_entry_selection(hass: HomeAssistant, mock_api: AsyncMock) -> None:
    await _setup(hass, **KEYS)
    second = await _setup(
        hass, **{**KEYS, CONF_USERNAME: "other", CONF_EV_ROOM_KEY: "room2"}
    )
    _respond(mock_api, {"result": "ok"})

    with pytest.raises(ServiceValidationError) as err:
        await _register(hass)
    assert err.value.translation_key == "entry_id_required"
    with pytest.raises(ServiceValidationError) as err:
        await _register(hass, entry_id="nope")
    assert err.value.translation_key == "entry_not_loaded"

    await _register(hass, entry_id=second.entry_id)
    assert [p["data"]["roomkey"] for p in _sent(mock_api)] == ["room2"]


@pytest.mark.parametrize(
    ("response", "key"),
    [
        ({"result": "fail"}, "command_failed"),
        (ELifeConnectionError("lost"), "visitor_car_unconfirmed"),
        (ELifeAuthError("expired"), "auth_failed"),
    ],
)
async def test_errors(
    hass: HomeAssistant, mock_api: AsyncMock, response: dict | Exception, key: str
) -> None:
    entry = await _setup(hass, **KEYS)
    _respond(mock_api, response)
    with pytest.raises(HomeAssistantError) as err:
        await _register(hass)
    assert err.value.translation_key == key
    await hass.async_block_till_done()
    has_reauth = any(entry.async_get_active_flows(hass, {"reauth"}))
    assert has_reauth is (key == "auth_failed")
