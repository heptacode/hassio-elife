"""Light platform."""

from __future__ import annotations

from typing import Any

from homeassistant.components.light import ColorMode, LightEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import ELifeConfigEntry, ELifeCoordinator
from .entity import ELifeDeviceEntity, handle_errors

# Commands go straight to the API client; let group actions run in parallel.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ELifeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        ELifeLight(coordinator, i, uid) for i, uid in enumerate(coordinator.light_uids)
    )


class ELifeLight(ELifeDeviceEntity, LightEntity):
    _attr_translation_key = "light"
    _attr_color_mode = ColorMode.ONOFF
    _attr_supported_color_modes = {ColorMode.ONOFF}

    def __init__(self, coordinator: ELifeCoordinator, index: int, uid: str) -> None:
        super().__init__(coordinator, f"light_{uid}", "lights", index)
        self._uid = uid
        self._attr_translation_placeholders = {"room": str(index)}

    @property
    def is_on(self) -> bool | None:
        data = self.device_data
        if data is None:
            return None
        return data.get("status") == "on"

    @handle_errors
    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.client.control_light(self._uid, "on")
        self._optimistic_set({"status": "on"})

    @handle_errors
    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.client.control_light(self._uid, "off")
        self._optimistic_set({"status": "off"})
