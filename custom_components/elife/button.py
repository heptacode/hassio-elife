"""Button platform: elevator call."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import ELifeConfigEntry, ELifeCoordinator
from .entity import ELifeEntity, handle_errors

# Commands go straight to the API client; let group actions run in parallel.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ELifeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([ELifeElevatorButton(entry.runtime_data)])


class ELifeElevatorButton(ELifeEntity, ButtonEntity):
    _attr_translation_key = "elevator"

    def __init__(self, coordinator: ELifeCoordinator) -> None:
        super().__init__(coordinator, "elevator")

    @handle_errors
    async def async_press(self) -> None:
        await self.coordinator.client.call_elevator(
            self.coordinator.elevator_uid, self.coordinator.elevator_direction
        )
