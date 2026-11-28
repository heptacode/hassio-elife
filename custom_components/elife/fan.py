"""Fan platform: ventilation (전열교환기)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.fan import FanEntity, FanEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util.percentage import (
    ordered_list_item_to_percentage,
    percentage_to_ordered_list_item,
)

from .coordinator import ELifeConfigEntry, ELifeCoordinator
from .entity import ELifeDeviceEntity, handle_errors

# Commands go straight to the API client; let group actions run in parallel.
PARALLEL_UPDATES = 0

PRESET_MODES = ["low", "middle", "high"]
DEFAULT_PRESET = "high"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ELifeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([ELifeVent(entry.runtime_data)])


class ELifeVent(ELifeDeviceEntity, FanEntity, RestoreEntity):
    _attr_translation_key = "vent"
    _attr_preset_modes = PRESET_MODES
    _attr_speed_count = len(PRESET_MODES)
    _attr_supported_features = (
        FanEntityFeature.PRESET_MODE
        | FanEntityFeature.SET_SPEED
        | FanEntityFeature.TURN_ON
        | FanEntityFeature.TURN_OFF
    )

    def __init__(self, coordinator: ELifeCoordinator) -> None:
        super().__init__(coordinator, "vent", "vent", None)
        self._last_preset: str = DEFAULT_PRESET

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        # The status API may not report the wind speed; remember the last one.
        if (state := await self.async_get_last_state()) is not None:
            preset = state.attributes.get("preset_mode")
            if preset in PRESET_MODES:
                self._last_preset = preset

    @property
    def is_on(self) -> bool | None:
        data = self.device_data
        if data is None:
            return None
        return data.get("status") == "on"

    @property
    def _current_preset(self) -> str:
        speed = (self.device_data or {}).get("wind_speed")
        return speed if speed in PRESET_MODES else self._last_preset

    @property
    def preset_mode(self) -> str | None:
        return self._current_preset if self.is_on else None

    @property
    def percentage(self) -> int | None:
        if self.is_on is None:
            return None
        if not self.is_on:
            return 0
        return ordered_list_item_to_percentage(PRESET_MODES, self._current_preset)

    async def _turn_on_with(self, preset: str) -> None:
        await self.coordinator.client.control_vent(
            self.coordinator.vent_uid, "on", preset
        )
        self._last_preset = preset
        self._optimistic_set({"status": "on", "wind_speed": preset})

    @handle_errors
    async def async_turn_on(
        self,
        percentage: int | None = None,
        preset_mode: str | None = None,
        **kwargs: Any,
    ) -> None:
        if preset_mode is None and percentage:
            preset_mode = percentage_to_ordered_list_item(PRESET_MODES, percentage)
        await self._turn_on_with(preset_mode or self._current_preset)

    @handle_errors
    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.client.control_vent(self.coordinator.vent_uid, "off")
        self._optimistic_set({"status": "off"})

    @handle_errors
    async def async_set_preset_mode(self, preset_mode: str) -> None:
        await self._turn_on_with(preset_mode)

    @handle_errors
    async def async_set_percentage(self, percentage: int) -> None:
        if percentage == 0:
            await self.coordinator.client.control_vent(self.coordinator.vent_uid, "off")
            self._optimistic_set({"status": "off"})
            return
        await self._turn_on_with(
            percentage_to_ordered_list_item(PRESET_MODES, percentage)
        )
