"""Diagnostics intentionally omit addresses, identities and credentials."""

from urllib.parse import urlsplit


async def async_get_config_entry_diagnostics(hass, entry):
    settings = dict(entry.data) | dict(entry.options)
    return {
        "integration_version": "0.1.0",
        "upstream_uses_https": urlsplit(settings.get("url", "")).scheme == "https",
        "verify_ssl": settings.get("verify_ssl", True),
        "allowed_user_count": len(settings.get("allowed_user_ids", [])),
        "loaded": entry.state.value == "loaded",
    }
