"""Tests for the config flow."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

from homeassistant.config_entries import SOURCE_IMPORT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.elife.api_client import ELifeAPIError, ELifeAuthError
from custom_components.elife.const import CONF_AC_UIDS, CONF_PASSWORD, DOMAIN

from .conftest import YAML_CONFIG

LOGIN = "custom_components.elife.api_client.ELifeAPIClient.async_login"


async def test_import_creates_entry(hass: HomeAssistant, mock_api: AsyncMock) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_IMPORT}, data=YAML_CONFIG
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_AC_UIDS] == ["ac-a", "ac-b"]


async def test_import_updates_existing_entry(
    hass: HomeAssistant, mock_api: AsyncMock
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id="user", data=YAML_CONFIG, version=2
    )
    entry.add_to_hass(hass)
    new = {**YAML_CONFIG, CONF_AC_UIDS: ["ac-z"]}
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_IMPORT}, data=new
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_AC_UIDS] == ["ac-z"]


async def test_import_errors(hass: HomeAssistant) -> None:
    for exc, reason in (
        (ELifeAuthError, "invalid_auth"),
        (ELifeAPIError, "cannot_connect"),
    ):
        with patch(LOGIN, AsyncMock(side_effect=exc)):
            result = await hass.config_entries.flow.async_init(
                DOMAIN, context={"source": SOURCE_IMPORT}, data=YAML_CONFIG
            )
        assert result["reason"] == reason


async def test_reauth(hass: HomeAssistant, mock_api: AsyncMock) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id="user", data=YAML_CONFIG, version=2
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"

    wrong = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"username": "other", "password": "x", "device_uuid": "uuid"},
    )
    assert wrong["reason"] == "wrong_account"

    result = await entry.start_reauth_flow(hass)
    with patch(LOGIN, AsyncMock(side_effect=ELifeAuthError)):
        bad = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"username": "user", "password": "bad", "device_uuid": "uuid"},
        )
    assert bad["errors"] == {"base": "invalid_auth"}

    ok = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"username": "user", "password": "new", "device_uuid": "uuid"},
    )
    await hass.async_block_till_done()
    assert ok["reason"] == "reauth_successful"
    assert entry.data[CONF_PASSWORD] == "new"
