"""Config flow for e-Life (YAML import + reauth)."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession
import voluptuous as vol

from .api_client import ELifeAPIClient, ELifeAuthError, ELifeError
from .const import (
    CONF_DEVICE_UUID,
    CONF_PASSWORD,
    CONF_USERNAME,
    DOMAIN,
    storage_key,
)

_LOGGER = logging.getLogger(__name__)


class ELifeConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for e-Life."""

    VERSION = 2

    async def _async_validate(
        self, data: Mapping[str, Any], entry_id: str | None = None
    ) -> str | None:
        """Try to log in. Returns an error key, or None on success.

        With ``entry_id`` the fresh token is persisted for that entry.
        """
        client = ELifeAPIClient(
            hass=self.hass,
            session=async_get_clientsession(self.hass),
            username=data[CONF_USERNAME],
            password=data[CONF_PASSWORD],
            device_uuid=data[CONF_DEVICE_UUID],
            storage_key=storage_key(entry_id) if entry_id else None,
        )
        try:
            await client.async_login()
        except ELifeAuthError:
            return "invalid_auth"
        except ELifeError:
            return "cannot_connect"
        except Exception:
            _LOGGER.exception("Unexpected error while validating e-Life credentials")
            return "unknown"
        return None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """UI setup is not supported; use configuration.yaml."""
        return self.async_abort(reason="yaml_only")

    # ------------------------------------------------------------------
    # YAML import flow
    # ------------------------------------------------------------------

    async def async_step_import(self, import_data: dict[str, Any]) -> ConfigFlowResult:
        """Create or update the entry from configuration.yaml.

        YAML is the source of truth: an existing entry is updated (and
        reloaded) whenever the YAML changes, without a network round trip.
        """
        data = dict(import_data)
        await self.async_set_unique_id(data[CONF_USERNAME])
        self._abort_if_unique_id_configured(updates=data)

        if error := await self._async_validate(data):
            _LOGGER.error("e-Life YAML import failed: %s", error)
            return self.async_abort(reason=error)

        return self.async_create_entry(title=data[CONF_USERNAME], data=data)

    # ------------------------------------------------------------------
    # Reauth flow (triggered by ConfigEntryAuthFailed)
    # ------------------------------------------------------------------

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()

        if user_input is not None:
            await self.async_set_unique_id(user_input[CONF_USERNAME])
            self._abort_if_unique_id_mismatch(reason="wrong_account")

            if error := await self._async_validate(user_input, entry.entry_id):
                errors["base"] = error
            else:
                return self.async_update_reload_and_abort(
                    entry, data_updates=user_input
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(
                    {
                        vol.Required(CONF_USERNAME): str,
                        vol.Required(CONF_PASSWORD): str,
                        vol.Required(CONF_DEVICE_UUID): str,
                    }
                ),
                {
                    CONF_USERNAME: entry.data.get(CONF_USERNAME),
                    CONF_DEVICE_UUID: entry.data.get(CONF_DEVICE_UUID),
                },
            ),
            errors=errors,
        )
