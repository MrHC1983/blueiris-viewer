"""HA-authenticated bootstrap and capability-authorized opaque UI3 routes."""

from aiohttp import web

from homeassistant.components.http import (
    HomeAssistantView,
    KEY_HASS_REFRESH_TOKEN_ID,
    KEY_HASS_USER,
)

from .const import COOKIE_NAME, DOMAIN, SESSION_SECONDS
from .proxy import VIEWER_ENTRY, isolated_headers
from .sessions import SessionDenied, check_same_origin, check_viewer_origin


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
            "iframe_url": runtime.prefix + "/" + runtime.sessions.viewer_capability(cookie) + VIEWER_ENTRY,
            "expires_in": SESSION_SECONDS,
        }, headers={"Cache-Control": "no-store", "Referrer-Policy": "same-origin"})
        response.set_cookie(COOKIE_NAME, cookie, path=cookie_path(entry_id),
                            max_age=SESSION_SECONDS, httponly=True,
                            secure=request.secure, samesite="Strict")
        return response


class ViewerProxyView(HomeAssistantView):
    url = f"/api/{DOMAIN}/{{entry_id}}/proxy/{{capability}}/{{path:.*}}"
    extra_urls = [f"/api/{DOMAIN}/{{entry_id}}/proxy/{{capability}}"]
    name = f"api:{DOMAIN}:proxy"
    # Sandboxed UI3 has no HA cookies or tokens. Each route requires a separate
    # short-lived read-only capability bound to a validated HA refresh session.
    requires_auth = False
    cors_allowed = False
    max_body_size = 2 * 1024 * 1024

    def __init__(self, entries):
        self.entries = entries

    async def _handle(self, request, entry_id, capability, path=""):
        runtime = self.entries.get(entry_id)
        try:
            if runtime is None:
                raise SessionDenied()
            check_viewer_origin(request)
            lease = await runtime.sessions.authorize_viewer(capability, request)
            if request.method == "OPTIONS":
                methods = request.headers.getall("Access-Control-Request-Method", [])
                fields = request.headers.getall("Access-Control-Request-Headers", [])
                if methods not in (["GET"], ["HEAD"], ["POST"]) or len(fields) > 1:
                    raise SessionDenied()
                requested = {x.strip().lower() for x in ",".join(fields).split(",") if x.strip()}
                if requested - {"content-type", "range", "x-requested-with"}:
                    raise SessionDenied()
                return web.Response(status=204, headers=isolated_headers() | {
                    "Access-Control-Allow-Methods": "GET, HEAD, POST",
                    "Access-Control-Allow-Headers": "Content-Type, Range, X-Requested-With",
                })
            # The raw URL preserves encoded clip IDs. A capability cannot choose
            # a different upstream host or escape this entry's fixed prefix.
            raw = request.raw_path
            prefix = runtime.prefix + "/" + capability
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
            raise web.HTTPForbidden(text="Open the Blue Iris Viewer panel with an allowed Home Assistant account.",
                                    headers=isolated_headers()) from None
        except web.HTTPException as error:
            error.headers.update(isolated_headers())
            raise

    async def get(self, request, entry_id, capability, path=""):
        return await self._handle(request, entry_id, capability, path)

    async def head(self, request, entry_id, capability, path=""):
        return await self._handle(request, entry_id, capability, path)

    async def post(self, request, entry_id, capability, path=""):
        return await self._handle(request, entry_id, capability, path)

    async def options(self, request, entry_id, capability, path=""):
        return await self._handle(request, entry_id, capability, path)
