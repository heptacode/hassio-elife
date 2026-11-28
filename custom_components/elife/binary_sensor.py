"""Binary sensor platform: smart door lock."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import ELifeConfigEntry, ELifeCoordinator
from .entity import ELifeDeviceEntity

# Coordinator-driven, read-only platform.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ELifeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    if coordinator.door_lock_uid:
        async_add_entities([ELifeDoorLock(coordinator)])


class ELifeDoorLock(ELifeDeviceEntity, BinarySensorEntity):
    """Door lock state. On means unlocked (HA lock device class)."""

    _attr_translation_key = "door_lock"
    _attr_device_class = BinarySensorDeviceClass.LOCK

    def __init__(self, coordinator: ELifeCoordinator) -> None:
        super().__init__(coordinator, "door_lock", "door_lock", None)

    @property
    def is_on(self) -> bool | None:
        data = self.device_data
        if data is None:
            return None
        status = data.get("status")
        if status is None:
            return None
        # "close" = locked; anything else (e.g. "open") = unlocked.
        return status != "close"
