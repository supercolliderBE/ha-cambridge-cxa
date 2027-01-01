"""Diagnostics download. Connection details are redacted, including inside error text."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any
from urllib.parse import urlsplit

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_DEVICE, CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant

from . import CXAConfigEntry
from .client import Endpoint, SerialEndpoint, TcpEndpoint

REDACTED = "**REDACTED**"
# A serial URL can carry secrets (e.g. an ESPHome noise key), so it is redacted too.
TO_REDACT = {CONF_HOST, CONF_PORT, CONF_DEVICE}


def _secrets(endpoint: Endpoint) -> list[str]:
    """Strings that identify the connection, longest first, as errors may quote them."""
    found = [str(endpoint)]  # the safe form that our own messages use
    if isinstance(endpoint, TcpEndpoint):
        found += [endpoint.host, str(endpoint.port)]
    elif isinstance(endpoint, SerialEndpoint):
        found.append(endpoint.url)
        # Network-backed serial URLs (socket://, rfc2217://, esphome://) may be
        # quoted by serialx as a (host, port) tuple, so redact the parts too.
        parts = urlsplit(endpoint.url)
        found += [p for p in (parts.netloc, parts.hostname) if p]
        if parts.port is not None:
            found.append(str(parts.port))
    return sorted({s for s in found if s}, key=len, reverse=True)


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: CXAConfigEntry
) -> dict[str, Any]:
    """Return connection and protocol diagnostics without connection identifiers."""
    client = entry.runtime_data
    conn = client._conn
    last_error = client.last_error
    if last_error:
        for secret in _secrets(client.endpoint):
            last_error = last_error.replace(secret, REDACTED)
    return {
        "entry": async_redact_data(dict(entry.data), TO_REDACT),
        "transport": "serial" if CONF_DEVICE in entry.data else "bridge",
        "state": asdict(client.state),
        "connection": {
            "connected": conn is not None and not conn.closed,
            "reconnect_count": client.reconnect_count,
            "last_error": last_error,
            "malformed_frames": conn.malformed_count if conn else None,
            "unknown_frames": conn.unknown_count if conn else None,
        },
    }
