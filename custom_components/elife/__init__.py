"""The e-Life integration."""

from __future__ import annotations

import logging
import re

from homeassistant.config_entries import SOURCE_IMPORT, ConfigEntry, ConfigEntryState
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv, entity_registry as er
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType
import voluptuous as vol

from .const import (
    ATTR_ENTRY_ID,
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
    DEFAULT_ELEVATOR_DIRECTION,
    DOMAIN,
    ELEVATOR_DIRECTIONS,
    LEGACY_STORAGE_KEY,
    SERVICE_CLEAR_TOKEN,
    STORAGE_VERSION,
    storage_key,
)
from .coordinator import ELifeConfigEntry, ELifeCoordinator, as_list

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CLIMATE,
    Platform.FAN,
    Platform.LIGHT,
    Platform.SENSOR,
]

CONFIG_SCHEMA = vol.Schema(
    {
        DOMAIN: vol.Schema(
            {
                vol.Required(CONF_USERNAME): cv.string,
                vol.Required(CONF_PASSWORD): cv.string,
                vol.Required(CONF_DEVICE_UUID): cv.string,
                vol.Required(CONF_AC_UIDS): vol.All(cv.ensure_list, [cv.string]),
                vol.Required(CONF_LIGHT_UIDS): vol.All(cv.ensure_list, [cv.string]),
                vol.Required(CONF_HEAT_UIDS): vol.All(cv.ensure_list, [cv.string]),
                vol.Required(CONF_VENT_UID): cv.string,
                vol.Required(CONF_ELEVATOR_UID): cv.string,
                vol.Optional(CONF_DOOR_LOCK_UID, default=""): cv.string,
                vol.Optional(
                    CONF_ELEVATOR_DIRECTION, default=DEFAULT_ELEVATOR_DIRECTION
                ): vol.In(ELEVATOR_DIRECTIONS),
                vol.Optional(CONF_EV_ROOM_KEY, default=""): cv.string,
                vol.Optional(CONF_EV_USER_KEY, default=""): cv.string,
            }
        )
    },
    extra=vol.ALLOW_EXTRA,
)

CLEAR_TOKEN_SCHEMA = vol.Schema({vol.Optional(ATTR_ENTRY_ID): cv.string})


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register services and import YAML configuration."""

    async def async_handle_clear_token(call: ServiceCall) -> None:
        entries = hass.config_entries.async_entries(DOMAIN)
        if target := call.data.get(ATTR_ENTRY_ID):
            entries = [e for e in entries if e.entry_id == target]
            if not entries:
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="entry_not_found",
                    translation_placeholders={"entry_id": target},
                )

        for entry in entries:
            if entry.state is ConfigEntryState.LOADED:
                await entry.runtime_data.client.async_clear_token()
            else:
                await Store(
                    hass, STORAGE_VERSION, storage_key(entry.entry_id)
                ).async_remove()
            await hass.config_entries.async_reload(entry.entry_id)

    hass.services.async_register(
        DOMAIN,
        SERVICE_CLEAR_TOKEN,
        async_handle_clear_token,
        schema=CLEAR_TOKEN_SCHEMA,
    )

    # Tokens used to live in one store shared by every entry.
    await Store(hass, STORAGE_VERSION, LEGACY_STORAGE_KEY).async_remove()

    if DOMAIN in config:
        hass.async_create_task(
            hass.config_entries.flow.async_init(
                DOMAIN,
                context={"source": SOURCE_IMPORT},
                data=config[DOMAIN],
            )
        )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ELifeConfigEntry) -> bool:
    coordinator = ELifeCoordinator(hass, entry)
    await coordinator.client.async_init()
    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ELifeConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Delete the persisted token when the entry is removed."""
    await Store(hass, STORAGE_VERSION, storage_key(entry.entry_id)).async_remove()


_LEGACY_INDEXED_ID = re.compile(r"^elife_(ac|heat|light)_(\d+)$")


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Migrate old config entries."""
    if entry.version > 2:
        return False

    if entry.version == 1:
        data = dict(entry.data)
        for key in (CONF_AC_UIDS, CONF_LIGHT_UIDS, CONF_HEAT_UIDS):
            data[key] = as_list(data.get(key))

        uids = {
            "ac": data[CONF_AC_UIDS],
            "heat": data[CONF_HEAT_UIDS],
            "light": data[CONF_LIGHT_UIDS],
        }

        @callback
        def _migrate_unique_id(reg_entry: er.RegistryEntry) -> dict[str, str] | None:
            # v1 ids were index based and not scoped to the entry,
            # e.g. "elife_ac_0" or "elife_vent".
            old = reg_entry.unique_id
            if not old.startswith(f"{DOMAIN}_"):
                return None
            if match := _LEGACY_INDEXED_ID.match(old):
                kind, index = match.group(1), int(match.group(2))
                if index >= len(uids[kind]):
                    return None
                new = f"{entry.entry_id}_{kind}_{uids[kind][index]}"
            else:
                new = f"{entry.entry_id}_{old.removeprefix(f'{DOMAIN}_')}"
            _LOGGER.debug("Migrating unique_id %s -> %s", old, new)
            return {"new_unique_id": new}

        await er.async_migrate_entries(hass, entry.entry_id, _migrate_unique_id)
        hass.config_entries.async_update_entry(entry, data=data, version=2)

    _LOGGER.debug("Migrated e-Life entry to version %s", entry.version)
    return True
