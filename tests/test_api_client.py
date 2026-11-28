"""Tests for the API client."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

from homeassistant.core import HomeAssistant
import pytest

from custom_components.elife.api_client import (
    ELifeAPIClient,
    ELifeAuthError,
    is_auth_error_response,
)


@pytest.mark.parametrize(
    ("status", "raw", "expected"),
    [
        (401, "", True),
        (200, "accountError2", True),
        (200, " requireLoginForAjax\n", True),
        (200, '"requireLoginForAjax"', True),
        (200, '{"result": "accountError2"}', True),
        (200, '{"code": 401}', True),
        (200, '{"data": {"status": "on"}}', False),
        (200, "<html>maintenance</html>", False),
        (200, "[1, 2]", False),
    ],
)
def test_is_auth_error_response(status: int, raw: str, expected: bool) -> None:
    assert is_auth_error_response(status, raw) is expected


def _client(hass: HomeAssistant) -> ELifeAPIClient:
    return ELifeAPIClient(hass, AsyncMock(), "user", "pass", "uuid")


async def test_concurrent_auth_errors_login_once(hass: HomeAssistant) -> None:
    """Many parallel requests hitting an expired token trigger one login."""
    client = _client(hass)
    client._token = "old"
    logins = 0

    async def do_login() -> str:
        nonlocal logins
        logins += 1
        await asyncio.sleep(0)
        return f"new{logins}"

    async def post(path, headers, payload=None):
        await asyncio.sleep(0)
        if path == "common/nativeToken.ajax":
            return 200, '{"value": "csrf"}'
        if headers["daelim_elife"] == "old":
            return 200, "requireLoginForAjax"
        return 200, '{"data": {}}'

    with (
        patch.object(client, "_do_login", side_effect=do_login),
        patch.object(client, "_post", side_effect=post),
    ):
        results = await asyncio.gather(
            *(client.get_ac_status(str(i)) for i in range(8))
        )

    assert logins == 1
    assert all(r == {"data": {}} for r in results)


async def test_auth_error_after_retry(hass: HomeAssistant) -> None:
    client = _client(hass)
    client._token = "old"

    async def post(path, headers, payload=None):
        if path == "common/nativeToken.ajax":
            return 200, '{"value": "csrf"}'
        return 200, "accountError2"

    with (
        patch.object(client, "_do_login", AsyncMock(return_value="new")),
        patch.object(client, "_post", side_effect=post),
        pytest.raises(ELifeAuthError),
    ):
        await client.get_ac_status("x")


async def test_login_rejected_is_auth_error(hass: HomeAssistant) -> None:
    """A plain-text auth marker from login.ajax is an auth error, not a connect error."""
    client = _client(hass)

    async def post(path, headers, payload=None):
        if path == "common/nativeToken.ajax":
            return 200, '{"value": "csrf"}'
        return 200, "accountError2"

    with patch.object(client, "_post", side_effect=post), pytest.raises(ELifeAuthError):
        await client.async_login()
