"""e-Life Smart API client."""

from __future__ import annotations

import asyncio
import contextlib
from datetime import date
import json
import logging
from typing import Any

from aiohttp import ClientError, ClientSession, ClientTimeout
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    APP_VERSION,
    AUTH_ERROR_MARKERS,
    BASE_URL,
    COMMAND_FAILURE_RESULTS,
    COMMAND_SUCCESS_RESULTS,
    CSRF_USER_AGENT,
    DEVICE_MAKE,
    DEVICE_MODEL,
    DEVICE_OS,
    DEVICE_OS_VERSION,
    MAX_CONCURRENT_REQUESTS,
    REQUEST_TIMEOUT,
    RETRY_DELAY,
    STORAGE_VERSION,
    USER_AGENT,
)

_LOGGER = logging.getLogger(__name__)


class ELifeError(Exception):
    """Base class for e-Life errors."""


class ELifeAuthError(ELifeError):
    """Raised when authentication fails even after a token refresh attempt."""


class ELifeAPIError(ELifeError):
    """Raised for non-auth API errors (bad payload, HTTP or network errors)."""


class ELifeCommandRejectedError(ELifeAPIError):
    """Raised when the server explicitly reports that a command failed."""


class ELifeConnectionError(ELifeAPIError):
    """Raised when the server could not be reached (timeout, disconnect)."""


def is_auth_error_response(status: int, raw: str) -> bool:
    """Detect authentication failures from status/text/json payloads."""
    if status == 401:
        return True

    normalized = raw.strip()
    if normalized in AUTH_ERROR_MARKERS:
        return True

    # Some endpoints wrap auth errors in JSON bodies.
    try:
        payload = json.loads(normalized)
    except (json.JSONDecodeError, ValueError):
        return False

    if isinstance(payload, str):
        return payload in AUTH_ERROR_MARKERS

    if not isinstance(payload, dict):
        return False

    markers = (
        payload.get("message"),
        payload.get("msg"),
        payload.get("error"),
        payload.get("result"),
        payload.get("code"),
        payload.get("resultCode"),
        payload.get("result_code"),
    )
    return any(
        str(marker) in AUTH_ERROR_MARKERS for marker in markers if marker is not None
    )


def check_command_result(path: str, result: dict) -> bool:
    """Raise if a command response reports failure.

    The success format is not documented. Explicit failure values raise;
    anything else that is not a known success value is logged with the raw
    response so it can be investigated.

    Returns True only if the response is a known success value.
    """
    marker = result.get("result")
    value = str(marker).strip().lower() if marker is not None else None
    if value in COMMAND_FAILURE_RESULTS:
        raise ELifeCommandRejectedError(
            f"{path} rejected the command: {_short(result)}"
        )
    if value not in COMMAND_SUCCESS_RESULTS:
        _LOGGER.warning(
            "Unexpected response to %s, the command may not have been applied: %s",
            path,
            _short(result),
        )
        return False
    return True


def _short(value: Any, limit: int = 500) -> str:
    """Compact JSON for log and error messages."""
    try:
        text = json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        text = repr(value)
    return text[:limit]


class ELifeAPIClient:
    """Authenticated HTTP client for smartelife.apt.co.kr."""

    def __init__(
        self,
        hass: HomeAssistant,
        session: ClientSession,
        username: str,
        password: str,
        device_uuid: str,
        storage_key: str | None = None,
    ) -> None:
        """Initialize the client.

        If ``storage_key`` is None the token is kept in memory only (used to
        validate credentials from the config flow).
        """
        self._session = session
        self._username = username
        self._password = password
        self._device_uuid = device_uuid
        self._store: Store[dict[str, Any]] | None = (
            Store(hass, STORAGE_VERSION, storage_key) if storage_key else None
        )
        self._token: str | None = None
        self._token_lock = asyncio.Lock()
        self._semaphore = asyncio.Semaphore(MAX_CONCURRENT_REQUESTS)
        self._timeout = ClientTimeout(total=REQUEST_TIMEOUT)

    # ------------------------------------------------------------------
    # Token persistence
    # ------------------------------------------------------------------

    async def async_init(self) -> None:
        """Load the persisted token from HA storage. Does not validate it."""
        if self._store is None:
            return
        data = await self._store.async_load()
        if data:
            self._token = data.get("token")
            _LOGGER.debug("Loaded persisted token from storage")

    async def async_clear_token(self) -> None:
        """Clear both the in-memory and the persisted token."""
        async with self._token_lock:
            self._token = None
            if self._store is not None:
                await self._store.async_remove()
        _LOGGER.debug("Cleared persisted token")

    async def async_login(self) -> None:
        """Force a fresh login. Raises ELifeAuthError on bad credentials."""
        await self._ensure_token(stale=self._token)

    # ------------------------------------------------------------------
    # Auth internals
    # ------------------------------------------------------------------

    async def _post(
        self, path: str, headers: dict[str, str], payload: dict | None = None
    ) -> tuple[int, str]:
        """POST and return (status, body).

        Network errors become ELifeConnectionError.
        """
        try:
            async with self._session.post(
                f"{BASE_URL}/{path}",
                headers=headers,
                json=payload,
                timeout=self._timeout,
            ) as resp:
                return resp.status, await resp.text()
        except (ClientError, TimeoutError) as err:
            # Some errors (e.g. TimeoutError) have an empty message.
            detail = f"{type(err).__name__}: {err}" if str(err) else type(err).__name__
            raise ELifeConnectionError(
                f"Error communicating with {path}: {detail}"
            ) from err

    async def _get_csrf(self) -> str:
        """Fetch a one-time CSRF token. Must be called before every request.

        Fetching a token has no side effects, so retry once on connection errors.
        """
        try:
            status, raw = await self._post(
                "common/nativeToken.ajax", {"User-Agent": CSRF_USER_AGENT}
            )
        except ELifeConnectionError as err:
            _LOGGER.debug("Retrying CSRF request after: %s", err)
            await asyncio.sleep(RETRY_DELAY)
            status, raw = await self._post(
                "common/nativeToken.ajax", {"User-Agent": CSRF_USER_AGENT}
            )
        if status >= 400:
            raise ELifeAPIError(f"CSRF request failed with HTTP {status}")
        try:
            return json.loads(raw)["value"]
        except (json.JSONDecodeError, KeyError, TypeError) as err:
            raise ELifeAPIError(f"Invalid CSRF response: {raw[:200]}") from err

    async def _do_login(self) -> str:
        """Perform credential login and return the new daelim_elife token."""
        csrf = await self._get_csrf()
        status, raw = await self._post(
            "login.ajax",
            {"User-Agent": USER_AGENT, "Origin": BASE_URL, "_csrf": csrf},
            {
                "input_dv_make_info": DEVICE_MAKE,
                "input_dv_model_info": DEVICE_MODEL,
                "input_dv_osver_info": DEVICE_OS_VERSION,
                "input_password": self._password,
                "input_memb_uid": "",
                "input_dv_uuid": self._device_uuid,
                "input_version": APP_VERSION,
                "input_acc_os_info": DEVICE_OS,
                "input_push_token": "",
                "input_flag": "login",
                "input_username": self._username,
                "input_hm_cd": "",
                "input_auto_login": "on",
            },
        )
        if is_auth_error_response(status, raw):
            raise ELifeAuthError(f"Login rejected: {raw.strip()[:200]}")
        if status >= 400:
            raise ELifeAPIError(f"Login failed with HTTP {status}")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as err:
            raise ELifeAPIError(f"Invalid login response: {raw[:200]}") from err

        token = payload.get("daelim_elife") if isinstance(payload, dict) else None
        if not token:
            raise ELifeAuthError("Login response missing daelim_elife token")
        return token

    async def _ensure_token(self, stale: str | None = None) -> str:
        """Return a valid token, logging in if needed. Only one login at a time.

        ``stale`` is the token that just failed. If another coroutine already
        replaced it while we waited for the lock, reuse the new token instead
        of logging in again.
        """
        async with self._token_lock:
            if self._token is not None and self._token != stale:
                return self._token
            _LOGGER.debug("Logging in to obtain a new token")
            token = await self._do_login()
            self._token = token
            if self._store is not None:
                await self._store.async_save({"token": token})
            return token

    # ------------------------------------------------------------------
    # Core request
    # ------------------------------------------------------------------

    async def _request(
        self,
        path: str,
        payload: dict,
        *,
        priority: bool = False,
        retry_connection: bool = True,
    ) -> dict:
        """POST to BASE_URL/path with auth headers.

        Retries once on an auth error (after re-login) and once on a connection
        error such as a dropped keep-alive connection. Device commands set an
        absolute state, so sending them twice is harmless. Requests that create
        something must pass ``retry_connection=False``: the server may have
        processed the request even though the response was lost.

        Polling requests share a concurrency limit. ``priority`` requests (user
        commands) skip it so they never wait behind a polling cycle.
        """
        token = self._token or await self._ensure_token()
        auth_retried = conn_retried = False

        while True:
            try:
                async with contextlib.nullcontext() if priority else self._semaphore:
                    # CSRF is a one-time token: fetch it fresh on every attempt.
                    csrf = await self._get_csrf()
                    status, raw = await self._post(
                        path,
                        {
                            "User-Agent": USER_AGENT,
                            "Origin": BASE_URL,
                            "_csrf": csrf,
                            "daelim_elife": token,
                        },
                        payload,
                    )
            except ELifeConnectionError as err:
                if conn_retried or not retry_connection:
                    raise
                conn_retried = True
                _LOGGER.debug("Retrying %s after: %s", path, err)
                await asyncio.sleep(RETRY_DELAY)
                continue

            if is_auth_error_response(status, raw):
                if auth_retried:
                    raise ELifeAuthError(
                        f"Authentication failed after retry: {raw.strip()[:200]}"
                    )
                auth_retried = True
                _LOGGER.debug(
                    "Auth error on %s (%s), refreshing token",
                    path,
                    raw.strip()[:50] or status,
                )
                token = await self._ensure_token(stale=token)
                continue

            if status >= 400:
                raise ELifeAPIError(f"{path} returned HTTP {status}")

            try:
                result = json.loads(raw)
            except json.JSONDecodeError as err:
                raise ELifeAPIError(f"Invalid JSON from {path}: {raw[:200]}") from err
            if not isinstance(result, dict):
                raise ELifeAPIError(f"Unexpected response from {path}: {raw[:200]}")
            _LOGGER.debug("%s %s -> %s", path, payload, raw[:1000])
            return result

    # ------------------------------------------------------------------
    # Status queries
    # ------------------------------------------------------------------

    async def _get_status(
        self, device_type: str, uid: str, *, priority: bool = False
    ) -> dict:
        return await self._request(
            "controls/device/status.ajax",
            {"type": device_type, "uid": uid},
            priority=priority,
        )

    async def get_ac_status(self, uid: str, *, priority: bool = False) -> dict:
        return await self._get_status("aircon", uid, priority=priority)

    async def get_light_status(self, uid: str, *, priority: bool = False) -> dict:
        return await self._get_status("light", uid, priority=priority)

    async def get_vent_status(self, uid: str, *, priority: bool = False) -> dict:
        return await self._get_status("vent", uid, priority=priority)

    async def get_heat_status(self, uid: str, *, priority: bool = False) -> dict:
        return await self._get_status("heat", uid, priority=priority)

    async def get_door_lock_status(self, uid: str) -> dict:
        return await self._get_status("smartdoor", uid)

    # ------------------------------------------------------------------
    # Control commands
    # ------------------------------------------------------------------

    async def _control(self, device_type: str, uid: str, operation: dict) -> dict:
        result = await self._request(
            "device/control.ajax",
            {"type": device_type, "uid": uid, "operation": operation},
            priority=True,
        )
        check_command_result("device/control.ajax", result)
        return result

    async def control_ac(self, uid: str, control: str, set_temp: str) -> dict:
        return await self._control(
            "aircon", uid, {"control": control, "set_temp": set_temp}
        )

    async def set_ac_mode(self, uid: str, mode: str) -> dict:
        return await self._control("aircon", uid, {"mode": mode})

    async def control_light(self, uid: str, control: str) -> dict:
        return await self._control("light", uid, {"control": control})

    async def control_vent(
        self, uid: str, control: str, wind_speed: str = "high"
    ) -> dict:
        operation: dict[str, str] = {"control": control}
        if control == "on":
            operation["off_rsv_time"] = "0"
            operation["wind_speed"] = wind_speed
        return await self._control("vent", uid, operation)

    async def control_heat(self, uid: str, control: str) -> dict:
        """Turn floor heating "on" or "off"."""
        return await self._control("heat", uid, {"control": control})

    async def set_heat_temp(self, uid: str, set_temp: str) -> dict:
        return await self._control("heat", uid, {"set_temp": set_temp})

    async def set_heat_mode(self, uid: str, mode: str) -> dict:
        return await self._control("heat", uid, {"mode": mode})

    async def call_elevator(self, uid: str, direction: str = "down") -> dict:
        result = await self._request(
            "common/data.ajax",
            {
                "header": {
                    "category": "elevator",
                    "type": "call",
                    "command": "control_request",
                },
                "data": {"uid": uid, "operation": {"control": direction}},
            },
            priority=True,
        )
        check_command_result("elevator call", result)
        return result

    async def register_visitor_car(
        self, room_key: str, user_key: str, car_number: str, visit_date: date
    ) -> tuple[dict, bool]:
        """Register a visitor car for one day.

        Returns (response, confirmed). ``confirmed`` is False if the response
        is not a known success value.
        """
        path = "controls/visitorCarAdd.ajax"
        result = await self._request(
            path,
            {
                "header": {
                    "category": "board",
                    "type": "visitor_car_book_add",
                    "command": "control_request",
                },
                "data": {
                    "roomkey": room_key,
                    "userkey": user_key,
                    "car_num": car_number,
                    "reg_date": visit_date.isoformat(),
                },
            },
            priority=True,
            retry_connection=False,
        )
        return result, check_command_result(path, result)

    # ------------------------------------------------------------------
    # Monitoring
    # ------------------------------------------------------------------

    async def get_outdoor_climate(self) -> dict:
        return await self._request(
            "main/weatherInfo.ajax", {"weather": "today", "air": "outdoor"}
        )

    async def get_energy(self) -> dict:
        now = dt_util.now()
        return await self._request(
            "common/data.ajax",
            {
                "header": {
                    "category": "ems",
                    "type": "current_use",
                    "command": "query_request",
                },
                "data": {"year": str(now.year), "month": str(now.month)},
            },
        )

    async def get_visitor(self) -> dict:
        return await self._request(
            "common/data.ajax",
            {
                "header": {
                    "category": "board",
                    "type": "visitor",
                    "command": "query_request",
                },
                # Images are never used; skip them to save bandwidth.
                "data": {"page": "1", "count": "1", "include_image": "N"},
            },
        )

    async def get_charger(self, ev_room_key: str, ev_user_key: str) -> dict:
        return await self._request(
            "common/data.ajax",
            {
                "tabType": "charger",
                "header": {
                    "category": "board",
                    "type": "ev_list",
                    "command": "query_request",
                },
                "data": {
                    "roomkey": ev_room_key,
                    "userkey": ev_user_key,
                    "count": "999",
                },
            },
        )
