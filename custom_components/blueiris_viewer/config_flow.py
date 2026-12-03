"""Configuration and access settings for Blue Iris Viewer."""

from collections.abc import Mapping
from contextlib import suppress
from typing import Any

from aiohttp import ClientError, ClientTimeout, DummyCookieJar
import probatio

from homeassistant import config_entries
from homeassistant.config_entries import ConfigFlowResult
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .proxy import (
    AuthenticationError,
    BlueIrisAuth,
    CannotConnect,
    ReadOnlyRequired,
    normalize_url,
)

DOMAIN = "blueiris_viewer"
DEFAULT_TITLE = "Blue Iris Viewer"


async def _active_users(
    hass: HomeAssistant,
) -> tuple[list[SelectOptionDict], set[str]]:
    """Offer only real, active Home Assistant user accounts."""
    users = [
        user
        for user in await hass.auth.async_get_users()
        if user.is_active and not user.system_generated
    ]
    users.sort(key=lambda user: ((user.name or "").casefold(), user.id))
    choices: list[SelectOptionDict] = [
        {"value": user.id, "label": f"{user.name or 'Home Assistant user'} ({user.id})"}
        for user in users
    ]
    return choices, {user.id for user in users}


def _selected_users(value: Any, active_ids: set[str]) -> list[str] | None:
    """Validate selections again at submission, independently of the selector."""
    if not isinstance(value, list) or not value:
        return None
    if any(not isinstance(user_id, str) or user_id not in active_ids for user_id in value):
        return None
    return list(dict.fromkeys(value))


def _sidebar_title(value: Any) -> str:
    if not isinstance(value, str):
        return DEFAULT_TITLE
    return value.strip() or DEFAULT_TITLE


def _connection_schema(
    defaults: Mapping[str, Any], *, password_optional: bool = False, credentials_only: bool = False
) -> dict:
    """Never prefill a stored or previously submitted password."""
    fields = {}
    if not credentials_only:
        url_key = (
            probatio.Required("url", default=defaults["url"])
            if defaults.get("url")
            else probatio.Required("url")
        )
        fields[url_key] = TextSelector(
            TextSelectorConfig(type=TextSelectorType.URL, autocomplete="url")
        )
    username_key = (
        probatio.Required("username", default=defaults["username"])
        if defaults.get("username")
        else probatio.Required("username")
    )
    fields[username_key] = TextSelector(
        TextSelectorConfig(type=TextSelectorType.TEXT, autocomplete="username")
    )
    password_key = (
        probatio.Optional(probatio.Secret("password"))
        if password_optional
        else probatio.Required(probatio.Secret("password"))
    )
    fields[password_key] = TextSelector(
        TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="current-password")
    )
    if not credentials_only:
        fields[probatio.Required("verify_ssl", default=defaults.get("verify_ssl", True))] = BooleanSelector()
    return fields


def _viewer_schema(
    choices: list[SelectOptionDict], defaults: Mapping[str, Any]
) -> dict:
    active_ids = {choice["value"] for choice in choices}
    candidates = defaults.get("allowed_user_ids", [])
    selected = (
        [user_id for user_id in candidates if isinstance(user_id, str) and user_id in active_ids]
        if isinstance(candidates, list)
        else []
    )
    users_key = (
        probatio.Required("allowed_user_ids", default=selected)
        if selected
        else probatio.Required("allowed_user_ids")
    )
    return {
        probatio.Required(
            "sidebar_title", default=_sidebar_title(defaults.get("sidebar_title"))
        ): TextSelector(),
        users_key: SelectSelector(
            SelectSelectorConfig(
                options=choices,
                multiple=True,
                custom_value=False,
                mode=SelectSelectorMode.DROPDOWN,
            )
        ),
    }


async def _validate_connection(
    hass: HomeAssistant, data: Mapping[str, Any]
) -> dict[str, str]:
    """Check the dedicated viewing account without keeping a test login."""
    try:
        url = normalize_url(data.get("url", ""))
    except ValueError:
        return {"base": "invalid_url"}
    username = data.get("username")
    password = data.get("password")
    if not isinstance(username, str) or not username or not isinstance(password, str) or not password:
        return {"base": "invalid_auth"}

    session = async_create_clientsession(
        hass,
        auto_cleanup=False,
        verify_ssl=data.get("verify_ssl", True),
        cookie_jar=DummyCookieJar(),
        auto_decompress=False,
    )
    state = None
    try:
        auth = BlueIrisAuth(session, url, username, password, ["validation"])
        state = await auth.ensure("validation")
    except ReadOnlyRequired:
        return {"base": "read_only_required"}
    except CannotConnect:
        return {"base": "cannot_connect"}
    except AuthenticationError:
        return {"base": "invalid_auth"}
    except (ClientError, TimeoutError):
        return {"base": "cannot_connect"}
    finally:
        try:
            if state is not None and state.token:
                # This releases only the successful validation session. A
                # logout failure must not reject otherwise valid credentials.
                with suppress(ClientError, TimeoutError):
                    async with session.post(
                        url + "/json",
                        json={"cmd": "logout", "session": state.token},
                        headers={"Cookie": "session=" + state.token, "Accept-Encoding": "identity"},
                        allow_redirects=False,
                        timeout=ClientTimeout(total=5),
                    ):
                        pass
        finally:
            # The HA helper requires detaching a session with auto_cleanup=False.
            session.detach()
    return {}


class BlueIrisViewerConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Set up a Blue Iris server and its explicit Home Assistant audience."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        return BlueIrisViewerOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        choices, active_ids = await _active_users(self.hass)
        errors: dict[str, str] = {} if active_ids else {"base": "no_users"}
        defaults: dict[str, Any] = {"verify_ssl": True, "sidebar_title": DEFAULT_TITLE}
        # HA's user-initiated flow context does not include the current user ID.
        # Require an explicit initial selection; never infer an audience.

        if user_input is not None:
            # Retain harmless form values after errors; passwords are excluded
            # by the schema builder even if supplied in this mapping.
            defaults.update(user_input)
            selected = _selected_users(user_input.get("allowed_user_ids"), active_ids)
            if not active_ids:
                errors = {"base": "no_users"}
            elif selected is None:
                errors = {"base": "invalid_users"}
            else:
                try:
                    url = normalize_url(user_input.get("url", ""))
                except ValueError:
                    errors = {"base": "invalid_url"}
                else:
                    self._async_abort_entries_match({"url": url})
                    await self.async_set_unique_id(url)
                    self._abort_if_unique_id_configured()
                    data = {
                        "url": url,
                        "username": user_input.get("username", ""),
                        "password": user_input.get("password", ""),
                        "verify_ssl": user_input.get("verify_ssl", True),
                        "sidebar_title": _sidebar_title(user_input.get("sidebar_title")),
                        "allowed_user_ids": selected,
                    }
                    if not (errors := await _validate_connection(self.hass, data)):
                        return self.async_create_entry(title=data["sidebar_title"], data=data)

        return self.async_show_form(
            step_id="user",
            data_schema=probatio.Schema(_connection_schema(defaults) | _viewer_schema(choices, defaults)),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        defaults = dict(entry.data)
        if user_input is not None:
            defaults.update(user_input)
            data = {
                "url": user_input.get("url", ""),
                "username": user_input.get("username", ""),
                # A blank password retains the saved value only in this flow.
                "password": user_input.get("password") or entry.data.get("password", ""),
                "verify_ssl": user_input.get("verify_ssl", True),
            }
            try:
                data["url"] = normalize_url(data["url"])
            except ValueError:
                errors = {"base": "invalid_url"}
            else:
                self._async_abort_entries_match({"url": data["url"]})
                if not (errors := await _validate_connection(self.hass, data)):
                    return self.async_update_reload_and_abort(
                        entry, unique_id=data["url"], data_updates=data
                    )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=probatio.Schema(_connection_schema(defaults, password_optional=True)),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        defaults = dict(entry.data)
        if user_input is not None:
            defaults.update(user_input)
            credentials = {
                "username": user_input.get("username", ""),
                "password": user_input.get("password", ""),
            }
            if not (errors := await _validate_connection(self.hass, dict(entry.data) | credentials)):
                return self.async_update_reload_and_abort(entry, data_updates=credentials)
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=probatio.Schema(_connection_schema(defaults, credentials_only=True)),
            errors=errors,
        )


class BlueIrisViewerOptionsFlow(config_entries.OptionsFlowWithReload):
    """Update only the viewer title and explicit access list."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        choices, active_ids = await _active_users(self.hass)
        entry = self.config_entry
        defaults = {
            "sidebar_title": entry.options.get("sidebar_title", entry.data.get("sidebar_title", DEFAULT_TITLE)),
            "allowed_user_ids": entry.options.get("allowed_user_ids", entry.data.get("allowed_user_ids", [])),
        }
        errors: dict[str, str] = {} if active_ids else {"base": "no_users"}
        if user_input is not None:
            defaults.update(user_input)
            selected = _selected_users(user_input.get("allowed_user_ids"), active_ids)
            if not active_ids:
                errors = {"base": "no_users"}
            elif selected is None:
                errors = {"base": "invalid_users"}
            else:
                return self.async_create_entry(
                    title="",
                    data={
                        "sidebar_title": _sidebar_title(user_input.get("sidebar_title")),
                        "allowed_user_ids": selected,
                    },
                )
        return self.async_show_form(
            step_id="init",
            data_schema=probatio.Schema(_viewer_schema(choices, defaults)),
            errors=errors,
        )
