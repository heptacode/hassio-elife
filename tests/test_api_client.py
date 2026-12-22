"""Tests for the API client."""

from __future__ import annotations

import asyncio
from datetime import date
from unittest.mock import AsyncMock, patch

from aiohttp import ServerDisconnectedError
from homeassistant.core import HomeAssistant
import pytest

from custom_components.elife.api_client import (
    ELifeAPIClient,
    ELifeAPIError,
    ELifeAuthError,
    ELifeConnectionError,
    check_command_result,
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


@pytest.fixture
def no_retry_delay():
    with patch("custom_components.elife.api_client.RETRY_DELAY", 0):
        yield


def _session_post(failures: dict[str, list[BaseException]]):
    """Fake ClientSession.post: raise queued errors per path, else succeed."""

    class _Resp:
        def __init__(self, body: str) -> None:
            self.status = 200
            self._body = body

        async def text(self) -> str:
            return self._body

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    calls: list[str] = []

    def post(url, **kwargs):
        path = url.split("/", 3)[3]
        calls.append(path)
        if failures.get(path):
            raise failures[path].pop(0)
        body = (
            '{"value": "csrf"}' if path == "common/nativeToken.ajax" else '{"data": {}}'
        )
        return _Resp(body)

    return post, calls


async def test_retries_once_on_disconnect(hass: HomeAssistant, no_retry_delay) -> None:
    client = _client(hass)
    client._token = "tok"
    post, calls = _session_post(
        {
            "device/control.ajax": [ServerDisconnectedError()],
            "common/nativeToken.ajax": [TimeoutError()],
        }
    )
    client._session.post = post
    assert await client.control_light("x", "on") == {"data": {}}
    assert calls.count("device/control.ajax") == 2


async def test_visitor_car_not_resent_on_disconnect(
    hass: HomeAssistant, no_retry_delay
) -> None:
    """The first request may have been processed; resending could duplicate it."""
    client = _client(hass)
    client._token = "tok"
    path = "controls/visitorCarAdd.ajax"
    post, calls = _session_post({path: [ServerDisconnectedError()]})
    client._session.post = post
    with pytest.raises(ELifeConnectionError):
        await client.register_visitor_car(
            "room", "user", "12가3456", date(2026, 12, 24)
        )
    assert calls.count(path) == 1


async def test_connection_error_after_retry(
    hass: HomeAssistant, no_retry_delay
) -> None:
    client = _client(hass)
    client._token = "tok"
    post, _ = _session_post({"device/control.ajax": [TimeoutError(), TimeoutError()]})
    client._session.post = post
    with pytest.raises(
        ELifeConnectionError, match=r"device/control\.ajax: TimeoutError$"
    ):
        await client.control_light("x", "on")


async def test_commands_skip_polling_limit(hass: HomeAssistant) -> None:
    """A user command must not wait for polling requests to free a slot."""
    client = _client(hass)
    client._token = "tok"
    post, calls = _session_post({})
    client._session.post = post
    # Simulate a polling cycle holding every slot.
    for _ in range(client._semaphore._value):
        await client._semaphore.acquire()

    async with asyncio.timeout(1):
        assert await client.control_light("x", "on") == {"data": {}}
    assert "device/control.ajax" in calls

    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.1):
            await client.get_light_status("x")


@pytest.mark.parametrize("result", ["fail", "ERROR", "false"])
def test_check_command_result_raises_on_failure(result: str) -> None:
    with pytest.raises(ELifeAPIError):
        check_command_result("device/control.ajax", {"result": result})


def test_check_command_result_logs_unknown(caplog: pytest.LogCaptureFixture) -> None:
    check_command_result("device/control.ajax", {"result": "ok"})
    assert "Unexpected response" not in caplog.text
    check_command_result("device/control.ajax", {"msg": "기기 응답 없음"})
    assert "Unexpected response" in caplog.text
    assert "기기 응답 없음" in caplog.text


async def test_control_rejected_raises(hass: HomeAssistant) -> None:
    client = _client(hass)
    with (
        patch.object(client, "_request", AsyncMock(return_value={"result": "fail"})),
        pytest.raises(ELifeAPIError),
    ):
        await client.control_light("uid", "off")
