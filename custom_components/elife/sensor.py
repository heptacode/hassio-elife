"""Sensor platform: outdoor climate, energy, visitor log, EV chargers."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    CONCENTRATION_MICROGRAMS_PER_CUBIC_METER,
    MATCH_ALL,
    PERCENTAGE,
    EntityCategory,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.typing import StateType

from .coordinator import ELifeConfigEntry, ELifeCoordinator
from .entity import ELifeEntity

# Coordinator-driven, read-only platform.
PARALLEL_UPDATES = 0

VISITOR_TYPE_CALL = "call"
VISITOR_TYPE_SECURITY = "security"


def _dig(data: Any, *path: str) -> Any:
    """Safely walk nested dicts/lists; returns None on any missing step."""
    for key in path:
        if isinstance(data, dict):
            data = data.get(key)
        elif isinstance(data, list) and key.isdigit() and int(key) < len(data):
            data = data[int(key)]
        else:
            return None
    return data


def _to_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _visitor_type(data: dict) -> str | None:
    call_type = _dig(data, "data", "list", "0", "call_type")
    if call_type is None:
        return None
    return VISITOR_TYPE_CALL if str(call_type) == "1" else VISITOR_TYPE_SECURITY


def _charger_list(data: dict) -> list:
    lst = _dig(data, "data", "list")
    return lst if isinstance(lst, list) else []


@dataclass(frozen=True, kw_only=True)
class ELifeSensorDescription(SensorEntityDescription):
    """Describes an e-Life sensor."""

    data_key: str
    value_fn: Callable[[dict], StateType]
    attrs_fn: Callable[[dict], dict[str, Any] | None] | None = None


SENSORS: tuple[ELifeSensorDescription, ...] = (
    ELifeSensorDescription(
        key="outdoor_temp",
        translation_key="outdoor_temperature",
        data_key="climate_outdoor",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: _to_float(_dig(d, "data", "weather", "temp")),
    ),
    ELifeSensorDescription(
        key="outdoor_pm10",
        translation_key="outdoor_pm10",
        data_key="climate_outdoor",
        device_class=SensorDeviceClass.PM10,
        native_unit_of_measurement=CONCENTRATION_MICROGRAMS_PER_CUBIC_METER,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: _to_float(_dig(d, "data", "air", "pm10value")),
    ),
    ELifeSensorDescription(
        key="outdoor_pm25",
        translation_key="outdoor_pm25",
        data_key="climate_outdoor",
        device_class=SensorDeviceClass.PM25,
        native_unit_of_measurement=CONCENTRATION_MICROGRAMS_PER_CUBIC_METER,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: _to_float(_dig(d, "data", "air", "pm25value")),
    ),
    ELifeSensorDescription(
        key="energy",
        translation_key="energy",
        data_key="energy",
        # The response schema is not documented, so the raw payload is
        # exposed as attributes (excluded from the recorder).
        value_fn=lambda d: "ok",
        attrs_fn=lambda d: d.get("data") if isinstance(d.get("data"), dict) else None,
    ),
    ELifeSensorDescription(
        key="last_visitor_time",
        translation_key="last_visitor_time",
        data_key="visitor",
        value_fn=lambda d: _dig(d, "data", "list", "0", "reg_num"),
    ),
    ELifeSensorDescription(
        key="last_visitor_door",
        translation_key="last_visitor_door",
        data_key="visitor",
        value_fn=lambda d: _dig(d, "data", "list", "0", "door_type"),
    ),
    ELifeSensorDescription(
        key="last_visitor_type",
        translation_key="last_visitor_type",
        data_key="visitor",
        device_class=SensorDeviceClass.ENUM,
        options=[VISITOR_TYPE_CALL, VISITOR_TYPE_SECURITY],
        value_fn=_visitor_type,
    ),
)

DOOR_LOCK_BATTERY_SENSOR = ELifeSensorDescription(
    key="door_lock_battery",
    translation_key="door_lock_battery",
    data_key="door_lock",
    device_class=SensorDeviceClass.BATTERY,
    native_unit_of_measurement=PERCENTAGE,
    state_class=SensorStateClass.MEASUREMENT,
    entity_category=EntityCategory.DIAGNOSTIC,
    value_fn=lambda d: _to_float(_dig(d, "data", "battery")),
)

CHARGER_SENSOR = ELifeSensorDescription(
    key="ev_charger",
    translation_key="ev_charger",
    data_key="charger",
    state_class=SensorStateClass.MEASUREMENT,
    value_fn=lambda d: len(_charger_list(d)),
    attrs_fn=lambda d: {"list": _charger_list(d)},
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ELifeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    descriptions = list(SENSORS)
    if coordinator.door_lock_uid:
        descriptions.append(DOOR_LOCK_BATTERY_SENSOR)
    if coordinator.has_charger:
        descriptions.append(CHARGER_SENSOR)
    async_add_entities(
        (ELifeRawSensor if desc.attrs_fn else ELifeSensor)(coordinator, desc)
        for desc in descriptions
    )


class ELifeSensor(ELifeEntity, SensorEntity):
    entity_description: ELifeSensorDescription

    def __init__(
        self, coordinator: ELifeCoordinator, description: ELifeSensorDescription
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def _payload(self) -> dict | None:
        value = self.coordinator.data.get(self.entity_description.data_key)
        return value if isinstance(value, dict) else None

    @property
    def available(self) -> bool:
        return super().available and self._payload is not None

    @property
    def native_value(self) -> StateType:
        payload = self._payload
        return None if payload is None else self.entity_description.value_fn(payload)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        payload = self._payload
        if payload is None or self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(payload)


class ELifeRawSensor(ELifeSensor):
    """Sensor exposing a raw payload as attributes."""

    # Raw payloads can be large; keep every attribute out of the recorder.
    _unrecorded_attributes = frozenset({MATCH_ALL})
