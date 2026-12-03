"""Home Assistant authenticated bootstrap and cookie-authorized UI3 routes."""

from aiohttp import web

from homeassistant.components.http import (
    HomeAssistantView,
    KEY_HASS_REFRESH_TOKEN_ID,
    KEY_HASS_USER,
)

from .const import COOKIE_NAME, DOMAIN, SESSION_SECONDS
from .proxy import VIEWER_ENTRY
from .sessions import SessionDenied, check_same_origin


def cookie_path(entry_id):
    """Include the bootstrap and proxy paths so renewal sees the old cookie."""
    return f"/api/{DOMAIN}/{entry_id}/"


def deny(entry_id, secure, *, clear_cookie=True):
    response = web.HTTPForbidden(text="Open the Blue Iris Viewer panel with an allowed Home Assistant account.")
    if clear_cookie:
        response.set_cookie(COOKIE_NAME, "", path=cookie_path(entry_id), max_age=0,
                            httponly=True, secure=secure, samesite="Strict")
    response.headers["Cache-Control"] = "no-store"
    return response


class ViewerSessionView(HomeAssistantView):
    url = f"/api/{DOMAIN}/{{entry_id}}/session"
    name = f"api:{DOMAIN}:session"
    requires_auth = True
    cors_allowed = False
    max_body_size = 16 * 1024

    def __init__(self, entries):
        self.entries = entries

    async def post(self, request, entry_id):
        runtime = self.entries.get(entry_id)
        if runtime is None:
            raise web.HTTPNotFound()
        old_cookie = request.cookies.get(COOKIE_NAME)
        try:
            check_same_origin(request)
        except SessionDenied:
            raise deny(entry_id, request.secure, clear_cookie=False) from None
        try:
            authorization = request.headers.getall("Authorization", [])
            if (len(authorization) != 1 or not authorization[0].lower().startswith("bearer ")
                    or request.content_type != "application/json"):
                raise SessionDenied()
            user = request.get(KEY_HASS_USER)
            refresh_token_id = request.get(KEY_HASS_REFRESH_TOKEN_ID)
            if user is None or not refresh_token_id:
                raise SessionDenied()
            try:
                data = await request.json()
            except (ValueError, UnicodeDecodeError):
                raise SessionDenied() from None
            if data != {}:
                raise SessionDenied()
            cookie, _lease = await runtime.sessions.issue(user.id, refresh_token_id, request, old_cookie)
        except SessionDenied:
            # Do not revoke a valid user's lease for an unauthenticated/cross-
            # origin request. issue() revokes old identity leases after normal
            # HA authentication, including an excluded user's account switch.
            raise deny(entry_id, request.secure) from None
        response = web.json_response({
            "iframe_url": runtime.prefix + VIEWER_ENTRY,
            "expires_in": SESSION_SECONDS,
        }, headers={"Cache-Control": "no-store", "Referrer-Policy": "same-origin"})
        response.set_cookie(COOKIE_NAME, cookie, path=cookie_path(entry_id),
                            max_age=SESSION_SECONDS, httponly=True,
                            secure=request.secure, samesite="Strict")
        return response


class ViewerProxyView(HomeAssistantView):
    url = f"/api/{DOMAIN}/{{entry_id}}/proxy/{{path:.*}}"
    extra_urls = [f"/api/{DOMAIN}/{{entry_id}}/proxy"]
    name = f"api:{DOMAIN}:proxy"
    # UI3 cannot add HA's Bearer header to every asset/media request. This view
    # instead requires the strictly checked, HA-bound viewer cookie below.
    requires_auth = False
    cors_allowed = False
    max_body_size = 2 * 1024 * 1024

    def __init__(self, entries):
        self.entries = entries

    async def _handle(self, request, entry_id, path=""):
        runtime = self.entries.get(entry_id)
        if runtime is None:
            raise web.HTTPNotFound()
        try:
            check_same_origin(request, require_ajax=request.method == "POST")
        except SessionDenied:
            raise deny(entry_id, request.secure, clear_cookie=False) from None
        try:
            lease = await runtime.sessions.authorize(request.cookies.get(COOKIE_NAME), request)
            # Derive the BI path from the raw URL to preserve encoded clip IDs;
            # never trust a client-supplied prefix, host or upstream URL.
            raw = request.raw_path
            prefix = runtime.prefix
            if raw == prefix or raw.startswith(prefix + "?"):
                raw_path = "/" + raw[len(prefix):]
            elif raw.startswith(prefix + "/"):
                raw_path = raw[len(prefix):]
            else:
                raise SessionDenied()
            with runtime.sessions.track(lease):
                return await runtime.proxy.handle(request, prefix=prefix, raw_path=raw_path,
                                                  user_id=lease.user_id, secure=request.secure)
        except SessionDenied:
            raise deny(entry_id, request.secure) from None

    async def get(self, request, entry_id, path=""):
        return await self._handle(request, entry_id, path)

    async def head(self, request, entry_id, path=""):
        return await self._handle(request, entry_id, path)

    async def post(self, request, entry_id, path=""):
        return await self._handle(request, entry_id, path)
