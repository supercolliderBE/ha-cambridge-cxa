"""Config flow: add or reconfigure an amplifier from the UI.

The amplifier is reached through a TCP-to-RS232 bridge or a serial port that
Home Assistant can reach (a local adapter or an ESPHome serial proxy such as
the Connect AUX-2). Both steps start with a menu to pick the connection type.

Validation only reads (power query plus versions). It never powers the
amplifier on, unmutes it or changes its source.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_DEVICE, CONF_HOST, CONF_PORT
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    SerialPortSelector,
    TextSelector,
)

from .client import (
    CXAConnectError,
    CXARejectedError,
    CXATimeoutError,
    DeviceInfo,
    Endpoint,
    SerialEndpoint,
    TcpEndpoint,
    fetch_device_info,
)
from .const import CONF_MODEL, DOMAIN, MANUFACTURER
from .protocol import Model

_LOGGER = logging.getLogger(__name__)

SUGGESTED_PORT = 8899  # common on USR bridges; not a documented default

_PORT_SELECTOR = NumberSelector(
    NumberSelectorConfig(min=1, max=65535, step=1, mode=NumberSelectorMode.BOX)
)
_MODEL_SELECTOR = SelectSelector(
    SelectSelectorConfig(
        # Translation keys must be lowercase; the stored value stays e.g. "CXA81".
        options=[m.value.lower() for m in Model],
        mode=SelectSelectorMode.DROPDOWN,
        translation_key="model",
    )
)
_MODEL_SCHEMA = vol.Schema(
    {vol.Required(CONF_MODEL, default=Model.CXA81.value.lower()): _MODEL_SELECTOR}
)


def _bridge_schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_HOST, default=defaults.get(CONF_HOST, vol.UNDEFINED)): TextSelector(),
            # Without a default the UI pre-fills the selector minimum (1). Suggest
            # a common bridge port instead; it is only a suggestion, not assumed.
            vol.Required(
                CONF_PORT,
                default=defaults.get(CONF_PORT, vol.UNDEFINED),
                description={"suggested_value": defaults.get(CONF_PORT, SUGGESTED_PORT)},
            ): _PORT_SELECTOR,
        }
    )


def _serial_schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(
                CONF_DEVICE, default=defaults.get(CONF_DEVICE, vol.UNDEFINED)
            ): SerialPortSelector(),
        }
    )


def _bridge_data(user_input: dict[str, Any]) -> dict[str, Any]:
    return {CONF_HOST: user_input[CONF_HOST].strip(), CONF_PORT: int(user_input[CONF_PORT])}


def _serial_data(user_input: dict[str, Any]) -> dict[str, Any]:
    return {CONF_DEVICE: user_input[CONF_DEVICE]}


def endpoint_from_data(data: dict[str, Any]) -> Endpoint:
    """Build the endpoint for an entry's data (serial if it has a device)."""
    if CONF_DEVICE in data:
        return SerialEndpoint(data[CONF_DEVICE])
    return TcpEndpoint(data[CONF_HOST], data[CONF_PORT])


async def _validate(endpoint: Endpoint) -> tuple[DeviceInfo | None, dict[str, str]]:
    """Run the read-only connection test; map failures to form errors."""
    try:
        return await fetch_device_info(endpoint), {}
    except CXAConnectError:
        return None, {"base": "cannot_connect"}
    except CXATimeoutError:
        return None, {"base": "no_response"}
    except CXARejectedError:
        return None, {"base": "rejected"}
    except Exception:
        _LOGGER.exception("Unexpected error while testing %s", endpoint)
        return None, {"base": "unknown"}


class CXAConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask how the amplifier is connected."""
        return self.async_show_menu(step_id="user", menu_options=["bridge", "serial"])

    async def async_step_bridge(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for model, bridge host and port, then test read-only."""
        return await self._async_create("bridge", user_input, _bridge_schema, _bridge_data)

    async def async_step_serial(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for model and serial port, then test read-only."""
        return await self._async_create("serial", user_input, _serial_schema, _serial_data)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask how the amplifier is connected now."""
        return self.async_show_menu(
            step_id="reconfigure", menu_options=["reconfigure_bridge", "reconfigure_serial"]
        )

    async def async_step_reconfigure_bridge(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Move to a bridge (e.g. new bridge IP), keeping the same device identity."""
        return await self._async_reconfigure(
            "reconfigure_bridge", user_input, _bridge_schema, _bridge_data
        )

    async def async_step_reconfigure_serial(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Move to a serial port, keeping the same device identity."""
        return await self._async_reconfigure(
            "reconfigure_serial", user_input, _serial_schema, _serial_data
        )

    async def _async_create(
        self,
        step_id: str,
        user_input: dict[str, Any] | None,
        schema: Any,
        to_data: Any,
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            data = to_data(user_input)
            self._async_abort_entries_match(data)
            _, errors = await _validate(endpoint_from_data(data))
            if not errors:
                # The protocol exposes no serial number, and IP, port or firmware
                # are not identities, so the device gets a generated stable ID.
                await self.async_set_unique_id(uuid.uuid4().hex)
                model = Model(user_input[CONF_MODEL].upper()).value
                return self.async_create_entry(
                    title=f"{MANUFACTURER} {model}", data={**data, CONF_MODEL: model}
                )
        full_schema = _MODEL_SCHEMA.extend(schema(user_input or {}).schema)
        return self.async_show_form(step_id=step_id, data_schema=full_schema, errors=errors)

    async def _async_reconfigure(
        self,
        step_id: str,
        user_input: dict[str, Any] | None,
        schema: Any,
        to_data: Any,
    ) -> ConfigFlowResult:
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data = to_data(user_input)
            self._async_abort_entries_match(data)
            _, errors = await _validate(endpoint_from_data(data))
            if not errors:
                # Replace the connection keys; keep the model and identity.
                return self.async_update_reload_and_abort(
                    entry, data={CONF_MODEL: entry.data[CONF_MODEL], **data}
                )
        return self.async_show_form(
            step_id=step_id,
            data_schema=schema(user_input or dict(entry.data)),
            errors=errors,
        )
