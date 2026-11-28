"""Climate platform: air conditioners and ondol floor heating."""

from __future__ import annotations

from typing import Any

from homeassistant.components.climate import (
    ATTR_HVAC_MODE,
    PRESET_AWAY,
    PRESET_HOME,
    ClimateEntity,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import ELifeConfigEntry, ELifeCoordinator
from .entity import ELifeDeviceEntity, handle_errors

# Commands go straight to the API client; let group actions run in parallel.
PARALLEL_UPDATES = 0

# e-Life API mode string <-> HA HVACMode
_MODE_TO_HA: dict[str, HVACMode] = {
    "cool": HVACMode.COOL,
    "heat": HVACMode.HEAT,
    "auto": HVACMode.AUTO,
    "dry": HVACMode.DRY,
    "fan": HVACMode.FAN_ONLY,
}
_HA_TO_MODE: dict[HVACMode, str] = {v: k for k, v in _MODE_TO_HA.items()}

DEFAULT_TARGET_TEMP = 24


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ELifeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    entities: list[ClimateEntity] = [
        ELifeAC(coordinator, i, uid) for i, uid in enumerate(coordinator.ac_uids)
    ]
    entities += [
        ELifeHeat(coordinator, i, uid) for i, uid in enumerate(coordinator.heat_uids)
    ]
    async_add_entities(entities)


class _ELifeClimate(ELifeDeviceEntity, ClimateEntity):
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_target_temperature_step = 1.0

    def __init__(
        self,
        coordinator: ELifeCoordinator,
        kind: str,
        data_key: str,
        index: int,
        uid: str,
    ) -> None:
        super().__init__(coordinator, f"{kind}_{uid}", data_key, index)
        self._uid = uid
        self._attr_translation_key = kind
        self._attr_translation_placeholders = {"room": str(index)}

    @property
    def current_temperature(self) -> float | None:
        return self._float("current_temp")

    @property
    def target_temperature(self) -> float | None:
        return self._float("set_temp")

    def _target_or_default(self) -> str:
        return str(int(self.target_temperature or DEFAULT_TARGET_TEMP))


class ELifeAC(_ELifeClimate):
    _attr_min_temp = 16.0
    _attr_max_temp = 30.0
    _attr_hvac_modes = [HVACMode.OFF, *_MODE_TO_HA.values()]
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )

    def __init__(self, coordinator: ELifeCoordinator, index: int, uid: str) -> None:
        super().__init__(coordinator, "ac", "ac", index, uid)

    @property
    def hvac_mode(self) -> HVACMode | None:
        data = self.device_data
        if data is None:
            return None
        if data.get("status") == "off":
            return HVACMode.OFF
        return _MODE_TO_HA.get(data.get("mode", ""), HVACMode.COOL)

    @handle_errors
    async def async_set_temperature(self, **kwargs: Any) -> None:
        hvac_mode: HVACMode | None = kwargs.get(ATTR_HVAC_MODE)
        if hvac_mode == HVACMode.OFF:
            await self._set_hvac_mode(HVACMode.OFF)
            return
        temp = kwargs.get(ATTR_TEMPERATURE)
        if temp is not None:
            set_temp = str(int(temp))
            await self.coordinator.client.control_ac(self._uid, "on", set_temp)
            self._optimistic_set({"set_temp": set_temp, "status": "on"})
        if hvac_mode is not None:
            await self._set_hvac_mode(hvac_mode)

    @handle_errors
    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        await self._set_hvac_mode(hvac_mode)

    async def _set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        client = self.coordinator.client
        if hvac_mode == HVACMode.OFF:
            await client.control_ac(self._uid, "off", self._target_or_default())
            self._optimistic_set({"status": "off"})
            return

        data = self.device_data or {}
        if data.get("status") != "on":
            await client.control_ac(self._uid, "on", self._target_or_default())
            self._optimistic_set({"status": "on"})

        mode = _HA_TO_MODE.get(hvac_mode, "cool")
        if data.get("mode") != mode:
            await client.set_ac_mode(self._uid, mode)
            self._optimistic_set({"mode": mode})

    async def async_turn_on(self) -> None:
        await self.async_set_hvac_mode(
            _MODE_TO_HA.get((self.device_data or {}).get("mode", ""), HVACMode.COOL)
        )


class ELifeHeat(_ELifeClimate):
    """Ondol floor heating."""

    _attr_min_temp = 5.0
    _attr_max_temp = 40.0
    _attr_hvac_modes = [HVACMode.OFF, HVACMode.HEAT]
    _attr_preset_modes = [PRESET_HOME, PRESET_AWAY]
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.PRESET_MODE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )

    def __init__(self, coordinator: ELifeCoordinator, index: int, uid: str) -> None:
        super().__init__(coordinator, "heat", "heat", index, uid)

    @property
    def hvac_mode(self) -> HVACMode | None:
        data = self.device_data
        if data is None:
            return None
        # Heating reports on/off in "control" ("on" / "off").
        if data.get("control") == "off":
            return HVACMode.OFF
        return HVACMode.HEAT

    @property
    def preset_mode(self) -> str | None:
        data = self.device_data
        if data is None:
            return None
        return PRESET_AWAY if data.get("mode") == "out" else PRESET_HOME

    @handle_errors
    async def async_set_temperature(self, **kwargs: Any) -> None:
        hvac_mode: HVACMode | None = kwargs.get(ATTR_HVAC_MODE)
        if hvac_mode is not None:
            await self._set_hvac_mode(hvac_mode)
            if hvac_mode == HVACMode.OFF:
                return
        temp = kwargs.get(ATTR_TEMPERATURE)
        if temp is None:
            return
        set_temp = str(int(temp))
        await self.coordinator.client.set_heat_temp(self._uid, set_temp)
        self._optimistic_set({"set_temp": set_temp})

    @handle_errors
    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        await self._set_hvac_mode(hvac_mode)

    async def _set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        # Heating only turns on with an explicit {"control": "on"}.
        control = "off" if hvac_mode == HVACMode.OFF else "on"
        await self.coordinator.client.control_heat(self._uid, control)
        self._optimistic_set({"control": control})

    @handle_errors
    async def async_set_preset_mode(self, preset_mode: str) -> None:
        mode = "out" if preset_mode == PRESET_AWAY else "heat"
        await self.coordinator.client.set_heat_mode(self._uid, mode)
        self._optimistic_set({"mode": mode})
