"""Blue Iris Viewer: a Core-native, read-only UI3 custom integration."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path

from aiohttp import ClientSession, ClientTimeout, DummyCookieJar

from homeassistant.components import frontend, panel_custom
from homeassistant.components.http import StaticPathConfig
from homeassistant.components.http.auth_util import async_user_not_allowed_do_auth
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryError, ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .const import DEFAULT_TITLE, DOMAIN, STATIC_PATH
from .http import ViewerProxyView, ViewerSessionView
from .proxy import AuthenticationError, BlueIrisProxy, CannotConnect, ReadOnlyRequired, normalize_url
from .sessions import ViewerSessionStore


@dataclass(repr=False)
class ViewerRuntime:
    session: ClientSession
    proxy: BlueIrisProxy
    sessions: ViewerSessionStore
    prefix: str
    panel_path: str

    async def async_close(self):
        tasks = {task for lease in self.sessions.leases.values() for task in lease.tasks}
        self.sessions.close()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self.proxy.auth.users.clear()
        self.proxy.auth.password = ""
        # HA owns the connector returned by its client helper. Detach this
        # dedicated cookie-free session without closing HA's shared connector.
        self.session.detach()


@dataclass
class IntegrationState:
    entries: dict[str, ViewerRuntime] = field(default_factory=dict)


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Register shared routes once; unloaded entries always fail closed."""
    state = IntegrationState()
    hass.data[DOMAIN] = state
    hass.http.register_view(ViewerSessionView(state.entries))
    hass.http.register_view(ViewerProxyView(state.entries))
    await hass.http.async_register_static_paths([
        StaticPathConfig(STATIC_PATH, str(Path(__file__).parent / "frontend"), True)
    ])
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Validate the viewing account and register the configured sidebar."""
    settings = dict(entry.data) | dict(entry.options)
    user_ids = settings.get("allowed_user_ids", [])
    if not isinstance(user_ids, list) or not user_ids or any(not isinstance(user_id, str) for user_id in user_ids):
        raise ConfigEntryError("Choose at least one active Home Assistant user in the integration options.")
    users = [await hass.auth.async_get_user(user_id) for user_id in user_ids]
    active_users = [user for user in users if user and user.is_active and not user.system_generated]
    if not active_users:
        raise ConfigEntryError("Choose at least one active Home Assistant user in the integration options.")
    try:
        url = normalize_url(settings["url"])
        username = settings["username"]
        password = settings["password"]
        if not isinstance(username, str) or not username or not isinstance(password, str) or not password:
            raise ValueError
    except (KeyError, ValueError, TypeError):
        raise ConfigEntryError("Reconfigure the Blue Iris URL and dedicated viewing account.") from None
    session = async_create_clientsession(
        hass, verify_ssl=settings.get("verify_ssl", True), auto_cleanup=False,
        cookie_jar=DummyCookieJar(), auto_decompress=False,
        timeout=ClientTimeout(total=None, connect=15, sock_read=120),
    )
    proxy = BlueIrisProxy(session, url, username, password, user_ids)
    try:
        # Setup validation is an administrator-configured backend operation,
        # independent of requests to the viewer. Only explicit users receive
        # sessions, and HTTP authorization still precedes every proxy request.
        await proxy.auth.ensure(active_users[0].id)
    except ReadOnlyRequired:
        session.detach()
        raise ConfigEntryError("Use a non-administrator Blue Iris account with clips enabled and all control/audio permissions disabled.") from None
    except CannotConnect:
        session.detach()
        raise ConfigEntryNotReady("Cannot reach the configured Blue Iris web server.") from None
    except AuthenticationError:
        session.detach()
        raise ConfigEntryAuthFailed("The Blue Iris viewing account could not sign in.") from None
    except BaseException:
        session.detach()
        raise

    runtime = ViewerRuntime(
        session=session,
        proxy=proxy,
        sessions=ViewerSessionStore(hass.auth, user_ids,
                                   lambda user, request: async_user_not_allowed_do_auth(hass, user, request)),
        prefix=f"/api/{DOMAIN}/{entry.entry_id}/proxy",
        panel_path=f"blueiris-viewer-{entry.entry_id.lower()}",
    )
    state = hass.data[DOMAIN]
    state.entries[entry.entry_id] = runtime
    try:
        await panel_custom.async_register_panel(
            hass,
            frontend_url_path=runtime.panel_path,
            webcomponent_name="blueiris-viewer-panel",
            module_url=f"{STATIC_PATH}/panel.js?v=0.1.0",
            sidebar_title=settings.get("sidebar_title", DEFAULT_TITLE),
            sidebar_icon="mdi:movie-play-outline",
            require_admin=all(user.is_admin for user in active_users),
            config={"entry_id": entry.entry_id, "title": settings.get("sidebar_title", DEFAULT_TITLE)},
            embed_iframe=False,
        )
    except BaseException:
        state.entries.pop(entry.entry_id, None)
        await runtime.async_close()
        raise
    entry.runtime_data = runtime

    @callback
    def user_changed(event):
        if user_id := event.data.get("user_id"):
            runtime.sessions.revoke_user(user_id)

    # Changing local-only status or access is also enforced on an already-open
    # stream; deactivation/removal normally revokes its HA token as well.
    entry.async_on_unload(hass.bus.async_listen("user_updated", user_changed))
    entry.async_on_unload(hass.bus.async_listen("user_removed", user_changed))


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Invalidate all leases and terminate video before detaching the client."""
    state = hass.data[DOMAIN]
    runtime = state.entries.pop(entry.entry_id, None)
    if runtime is None:
        return
    frontend.async_remove_panel(hass, runtime.panel_path)
    await runtime.async_close()
