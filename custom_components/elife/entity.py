"""Base entity for e-Life."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Coroutine
from functools import wraps
from typing import Any, Concatenate

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api_client import ELifeAuthError, ELifeError
from .const import DOMAIN, MANUFACTURER, MODEL
from .coordinator import ELifeCoordinator


class ELifeEntity(CoordinatorEntity[ELifeCoordinator]):
    """Common base: device info and unique id prefix."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: ELifeCoordinator, key: str) -> None:
        super().__init__(coordinator)
        entry_id = coordinator.config_entry.entry_id
        self._attr_unique_id = f"{entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry_id)},
            name="e-Life",
            manufacturer=MANUFACTURER,
            model=MODEL,
        )

    async def _async_after_command(self) -> None:
        """Hook run after a successful command."""


class ELifeDeviceEntity(ELifeEntity):
    """Entity backed by one item of a per-device list in coordinator data.

    ``data_key`` is the coordinator data key ("ac", "lights", ...). For list
    data ``index`` selects the item; for single-item data use ``index=None``.
    """

    def __init__(
        self,
        coordinator: ELifeCoordinator,
        key: str,
        data_key: str,
        index: int | None,
    ) -> None:
        super().__init__(coordinator, key)
        self._data_key = data_key
        self._index = index

    def _raw(self) -> dict | None:
        value = self.coordinator.data.get(self._data_key)
        if self._index is not None:
            if not isinstance(value, list) or self._index >= len(value):
                return None
            value = value[self._index]
        return value if isinstance(value, dict) else None

    @property
    def device_data(self) -> dict | None:
        raw = self._raw()
        if raw is None:
            return None
        data = raw.get("data")
        return data if isinstance(data, dict) else None

    @property
    def available(self) -> bool:
        return super().available and self.device_data is not None

    async def _async_after_command(self) -> None:
        """Re-read the device so the entity reflects the real state."""
        await self.coordinator.async_confirm_device(self._data_key, self._index)

    def _optimistic_set(self, fields: dict[str, Any]) -> None:
        """Update coordinator data in place and notify listeners immediately."""
        raw = self._raw()
        if raw is None:
            return
        data = raw.get("data")
        if not isinstance(data, dict):
            data = raw["data"] = {}
        data.update(fields)
        self.coordinator.async_mark_commanded(self._data_key, self._index)
        self.coordinator.async_set_updated_data(self.coordinator.data)

    def _float(self, field: str) -> float | None:
        data = self.device_data
        if data is None:
            return None
        try:
            return float(data[field])
        except (KeyError, TypeError, ValueError):
            return None


def handle_errors[E: ELifeEntity, **P](
    func: Callable[Concatenate[E, P], Awaitable[Any]],
) -> Callable[Concatenate[E, P], Coroutine[Any, Any, None]]:
    """Run an entity action, then re-read the device state.

    API errors become HomeAssistantError; auth errors also start reauth.
    """

    @wraps(func)
    async def wrapper(self: E, *args: P.args, **kwargs: P.kwargs) -> None:
        try:
            await func(self, *args, **kwargs)
            await self._async_after_command()
        except ELifeAuthError as err:
            self.coordinator.config_entry.async_start_reauth(self.hass)
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="auth_failed",
            ) from err
        except ELifeError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="command_failed",
                translation_placeholders={"error": str(err)},
            ) from err

    return wrapper
