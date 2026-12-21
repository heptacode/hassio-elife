"""Data update coordinator for e-Life."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from datetime import datetime
import json
import logging
import time
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api_client import ELifeAPIClient, ELifeAuthError, ELifeError
from .const import (
    COMMAND_GRACE,
    CONF_AC_UIDS,
    CONF_DEVICE_UUID,
    CONF_DOOR_LOCK_UID,
    CONF_ELEVATOR_DIRECTION,
    CONF_ELEVATOR_UID,
    CONF_EV_ROOM_KEY,
    CONF_EV_USER_KEY,
    CONF_HEAT_UIDS,
    CONF_LIGHT_UIDS,
    CONF_PASSWORD,
    CONF_USERNAME,
    CONF_VENT_UID,
    CONFIRM_DELAY,
    DEFAULT_ELEVATOR_DIRECTION,
    DEVICE_SCAN_INTERVAL,
    DOMAIN,
    SLOW_SCAN_INTERVAL,
    UPDATE_TIMEOUT,
    storage_key,
)

_LOGGER = logging.getLogger(__name__)

type ELifeConfigEntry = ConfigEntry[ELifeCoordinator]

# Device groups holding one device; stored as a dict instead of a list.
SINGLE_DEVICE_KEYS = ("vent", "door_lock")
SLOW_KEYS = ("climate_outdoor", "energy", "visitor", "charger")


def as_list(value: Any) -> list[str]:
    """Return a UID list from either a list or a legacy JSON string."""
    if isinstance(value, list):
        return [str(v) for v in value]
    if isinstance(value, str) and value:
        return [str(v) for v in json.loads(value)]
    return []


class ELifeCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Poll all e-Life devices and monitoring endpoints."""

    config_entry: ELifeConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ELifeConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=DEVICE_SCAN_INTERVAL,
        )
        data = entry.data
        self.ac_uids = as_list(data[CONF_AC_UIDS])
        self.light_uids = as_list(data[CONF_LIGHT_UIDS])
        self.heat_uids = as_list(data[CONF_HEAT_UIDS])
        self.vent_uid: str = data[CONF_VENT_UID]
        self.door_lock_uid: str = data.get(CONF_DOOR_LOCK_UID, "")
        self.elevator_uid: str = data[CONF_ELEVATOR_UID]
        self.elevator_direction: str = data.get(
            CONF_ELEVATOR_DIRECTION, DEFAULT_ELEVATOR_DIRECTION
        )
        self.ev_room_key: str = data.get(CONF_EV_ROOM_KEY, "")
        self.ev_user_key: str = data.get(CONF_EV_USER_KEY, "")
        self._slow_fetched_at: datetime | None = None
        self._last_failures = 0
        # Monitoring key -> last unusable response that was logged.
        self._bad_slow: dict[str, str] = {}
        # (data key, list index or None) -> monotonic time of the last command
        self._commanded: dict[tuple[str, int | None], float] = {}

        self.client = ELifeAPIClient(
            hass=hass,
            session=async_get_clientsession(hass),
            username=data[CONF_USERNAME],
            password=data[CONF_PASSWORD],
            device_uuid=data[CONF_DEVICE_UUID],
            storage_key=storage_key(entry.entry_id),
        )

    @property
    def has_charger(self) -> bool:
        return bool(self.ev_room_key and self.ev_user_key)

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            async with asyncio.timeout(UPDATE_TIMEOUT):
                return await self._fetch_all()
        except ELifeAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except TimeoutError as err:
            raise UpdateFailed("Timeout fetching e-Life data") from err

    async def _gather(
        self, label: str, keys: list[str], coros: list[Awaitable[dict]]
    ) -> tuple[list[dict | None], int]:
        """Run requests concurrently.

        Auth errors are re-raised so reauth can start. Other failures are
        logged and turned into None. Returns (results, failure_count).
        """
        results = await asyncio.gather(*coros, return_exceptions=True)
        out: list[dict | None] = []
        failures = 0
        for key, result in zip(keys, results, strict=True):
            if isinstance(result, ELifeAuthError):
                raise result
            if isinstance(result, BaseException):
                failures += 1
                _LOGGER.debug("Failed to fetch %s %s: %s", label, key, result)
                out.append(None)
            else:
                out.append(result)
        return out, failures

    async def async_confirm_device(self, data_key: str, index: int | None) -> None:
        """Re-read one device's status after a command and publish it.

        The status request skips the polling queue. Auth errors propagate;
        other failures keep the optimistic state until the next poll.
        """
        client = self.client
        if data_key == "vent":
            fetch = client.get_vent_status(self.vent_uid, priority=True)
        else:
            uids, getter = {
                "ac": (self.ac_uids, client.get_ac_status),
                "lights": (self.light_uids, client.get_light_status),
                "heat": (self.heat_uids, client.get_heat_status),
            }[data_key]
            if index is None or index >= len(uids):
                return
            fetch = getter(uids[index], priority=True)

        await asyncio.sleep(CONFIRM_DELAY)
        try:
            result = await fetch
        except ELifeAuthError:
            raise
        except ELifeError as err:
            _LOGGER.debug("Could not confirm %s %s: %s", data_key, index, err)
            return

        if self.data is None:
            return
        if index is None:
            self.data[data_key] = result
        else:
            items = self.data.get(data_key)
            if not isinstance(items, list) or index >= len(items):
                return
            items[index] = result
        # Fresh data: don't let a poll that started earlier overwrite it.
        self.async_mark_commanded(data_key, index)
        self.async_set_updated_data(self.data)

    @callback
    def async_mark_commanded(self, data_key: str, index: int | None) -> None:
        """Record that a device was just commanded (see _keep_optimistic)."""
        self._commanded[(data_key, index)] = time.monotonic()

    def _keep_optimistic(self, data: dict[str, Any], started: float) -> None:
        """Don't let a stale poll revert a device that was just commanded.

        A poll that started before a command (or within COMMAND_GRACE after
        it, while the device may still be applying it) can return the old
        state. For those devices keep the current, optimistic value; the
        next poll picks up the real state.
        """
        previous = self.data or {}
        for (key, index), commanded_at in list(self._commanded.items()):
            if commanded_at < started - COMMAND_GRACE:
                del self._commanded[(key, index)]
                continue
            old = previous.get(key)
            if index is None:
                data[key] = old
                continue
            new = data.get(key)
            if (
                isinstance(old, list)
                and isinstance(new, list)
                and index < len(old)
                and index < len(new)
            ):
                new[index] = old[index]

    def _device_groups(self) -> list[tuple[str, list[str], list[Awaitable[dict]]]]:
        """Status requests for every configured device, grouped by data key."""
        client = self.client
        groups: list[tuple[str, list[str], list[Awaitable[dict]]]] = [
            ("ac", self.ac_uids, [client.get_ac_status(u) for u in self.ac_uids]),
            (
                "lights",
                self.light_uids,
                [client.get_light_status(u) for u in self.light_uids],
            ),
            (
                "heat",
                self.heat_uids,
                [client.get_heat_status(u) for u in self.heat_uids],
            ),
            ("vent", [self.vent_uid], [client.get_vent_status(self.vent_uid)]),
        ]
        if self.door_lock_uid:
            groups.append(
                (
                    "door_lock",
                    [self.door_lock_uid],
                    [client.get_door_lock_status(self.door_lock_uid)],
                )
            )
        return groups

    def _check_slow(
        self, keys: list[str], results: list[dict | None]
    ) -> tuple[list[dict | None], int]:
        """Treat monitoring responses without a "data" object as failures.

        Such a response is usually an error the server reports with HTTP 200.
        Its body is logged once (until it changes) to show what went wrong.
        """
        out: list[dict | None] = []
        invalid = 0
        for key, result in zip(keys, results, strict=True):
            if result is None or isinstance(result.get("data"), dict):
                if result is not None and self._bad_slow.pop(key, None):
                    _LOGGER.info("e-Life %s data is available again", key)
                out.append(result)
                continue
            invalid += 1
            out.append(None)
            body = json.dumps(result, ensure_ascii=False)[:500]
            if self._bad_slow.get(key) != body:
                self._bad_slow[key] = body
                _LOGGER.warning("e-Life %s response has no data: %s", key, body)
        return out, invalid

    async def _fetch_all(self) -> dict[str, Any]:
        started = time.monotonic()
        client = self.client
        groups = self._device_groups()

        now = dt_util.utcnow()
        fetch_slow = (
            self._slow_fetched_at is None
            or self.data is None
            or now - self._slow_fetched_at >= SLOW_SCAN_INTERVAL
        )
        slow_keys: list[str] = []
        slow_coros: list[Awaitable[dict]] = []
        if fetch_slow:
            slow_keys = ["climate_outdoor", "energy", "visitor"]
            slow_coros = [
                client.get_outdoor_climate(),
                client.get_energy(),
                client.get_visitor(),
            ]
            if self.has_charger:
                slow_keys.append("charger")
                slow_coros.append(
                    client.get_charger(self.ev_room_key, self.ev_user_key)
                )

        all_results = await asyncio.gather(
            *(self._gather(label, keys, coros) for label, keys, coros in groups),
            self._gather("monitoring", slow_keys, slow_coros),
        )
        *device_results, (slow_results, slow_failures) = all_results

        data: dict[str, Any] = {}
        total = failures = 0
        for (label, keys, _), (results, failed) in zip(
            groups, device_results, strict=True
        ):
            data[label] = results[0] if label in SINGLE_DEVICE_KEYS else results
            total += len(keys)
            failures += failed

        if fetch_slow:
            slow_results, invalid = self._check_slow(slow_keys, slow_results)
            slow_failures += invalid
            previous = self.data or {}
            for key, result in zip(slow_keys, slow_results, strict=True):
                # Slow data is informational; keep the last good value.
                data[key] = result if result is not None else previous.get(key)
            total += len(slow_keys)
            failures += slow_failures
            # Retry on the next cycle if anything failed.
            if slow_failures == 0:
                self._slow_fetched_at = now
        else:
            for key in SLOW_KEYS:
                data[key] = self.data.get(key)

        if total and failures == total:
            raise UpdateFailed("All e-Life requests failed")
        if failures != self._last_failures:
            if failures:
                _LOGGER.warning(
                    "%s of %s e-Life requests failed; enable debug logging for details",
                    failures,
                    total,
                )
            else:
                _LOGGER.info("All e-Life requests succeeded again")
            self._last_failures = failures
        self._keep_optimistic(data, started)
        return data
