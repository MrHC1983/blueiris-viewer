"""Fixed-target, read-only UI3 protocol adapter with server-only BI sessions.

This module intentionally imports no Home Assistant code so its transport and
permission boundaries can be tested with an isolated aiohttp server.
"""

import asyncio
import hashlib
import json
import logging
import re
import secrets
import zlib
from dataclasses import dataclass, field
from http.cookies import SimpleCookie
from urllib.parse import parse_qsl, unquote, urlencode, urljoin, urlsplit

from aiohttp import ClientError, ClientSession, ClientTimeout, web
from multidict import CIMultiDict
from yarl import URL

MAX_HTML_BYTES = 2 * 1024 * 1024


MAX_JSON_BYTES = 16 * 1024 * 1024


SESSION_RE = re.compile(r"^[A-Za-z0-9_-]{16,256}$")


VIEWER_ENTRY = "/ui3.htm?tab=clips&clipview=alerts&maximize=0"


LATEST_OVERRIDE = b"""
;OverrideDefaultSetting('ui3_openARecording','First',true,false,0);
OverrideDefaultSetting('bi_rememberMe','0',false,true,0);
OverrideDefaultSetting('bi_username','',false,true,0);
OverrideDefaultSetting('bi_password','',false,true,0);
OverrideDefaultSetting('ui3_feature_enabled_volumeBar','0',false,true,0);
OverrideDefaultSetting('ui3_feature_enabled_profileStatus','0',false,true,0);
OverrideDefaultSetting('ui3_feature_enabled_stopLight','0',false,true,0);
OverrideDefaultSetting('ui3_feature_enabled_globalSchedule','0',false,true,0);
OverrideDefaultSetting('ui3_feature_enabled_ptzControls','0',false,true,0);
OverrideDefaultSetting('ui3_pc_delete_button','0',false,true,0);
"""


READ_COMMAND_FIELDS = {
    "login": {"cmd", "session", "response", "uuid", "devicetype"},
    "logout": {"cmd", "session"},
    "status": {"cmd", "session"},
    "camlist": {"cmd", "session", "reset"},
    "cliplist": {"cmd", "session", "camera", "startdate", "enddate", "search", "view", "tiles"},
    "alertlist": {"cmd", "session", "camera", "startdate", "enddate", "search", "view", "tiles"},
    "clipstats": {"cmd", "session", "path"},
    "timeline": {"cmd", "session", "startdate", "enddate", "msecpp", "camera"},
}


MEDIA_QUERY_FIELDS = frozenset({
    "session", "audio", "stream", "w", "h", "q", "kbps", "fps", "gop", "zfl",
    "preset", "profile", "d2w", "frc", "vc", "vcs", "rc", "extend", "flags",
    "mask", "time", "pos", "speed", "decode", "addmotion", "addoverlay",
    "cache", "nc", "codec", "offset",
})


HOP_HEADERS = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailer", "transfer-encoding", "upgrade",
}


LOG = logging.getLogger(__name__)


@dataclass(repr=False)
class UserSession:
    public_token: str = field(default_factory=lambda: secrets.token_hex(16))
    token: str = ""
    login_response: dict = field(default_factory=dict)
    retry_after: float = 0.0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class AuthenticationError(Exception):
    """Deliberately contains no upstream message, account name or credential."""


class CannotConnect(AuthenticationError):
    """The configured Blue Iris endpoint could not be reached or understood."""


class ReadOnlyRequired(AuthenticationError):
    """The supplied account is not a dedicated viewing account."""


def normalize_url(value):
    """Accept an administrator-configured HTTP(S) origin and optional base path."""
    try:
        validate_path(urlsplit(value).path or "/")
        parsed = URL(value)
        if (parsed.scheme not in {"http", "https"} or not parsed.host
                or parsed.user is not None or parsed.password is not None
                or parsed.query_string or parsed.fragment):
            raise ValueError
        validate_path(parsed.raw_path)
        return str(parsed.with_path(parsed.path.rstrip("/")).with_query(None)).rstrip("/")
    except (ValueError, TypeError, web.HTTPException):
        raise ValueError("Use an HTTP(S) Blue Iris URL without credentials, query or fragment.") from None


def validate_permissions(data):
    """Reject the control capabilities Blue Iris reports in login metadata."""
    if not isinstance(data, dict) or data.get("admin") not in (False, 0):
        raise ReadOnlyRequired()
    for key in ("changeprofile", "ptz", "ptzpresetset", "audio", "clipcreate"):
        if data.get(key) not in (None, False, 0):
            raise ReadOnlyRequired()
    if data.get("clips") not in (True, 1):
        raise ReadOnlyRequired()


class BlueIrisAuth:
    def __init__(self, session, upstream_url, username, password, user_ids):
        self.upstream_url = normalize_url(upstream_url)
        self.session = session
        self.username = username
        self.password = password
        self.users = {user_id: UserSession() for user_id in user_ids}

    async def _login_json(self, data):
        async with self.session.post(
            self.upstream_url + "/json", json=data,
            headers={"Accept-Encoding": "identity"},
            allow_redirects=False, timeout=ClientTimeout(total=20),
        ) as response:
            if response.status != 200:
                raise CannotConnect()
            value = json.loads(await read_small_response(response))
            if not isinstance(value, dict):
                raise AuthenticationError()
            return value

    async def ensure(self, user_id, failed_token=None):
        state = self.users[user_id]
        async with state.lock:
            # Concurrent requests that failed with an old session reuse the
            # first successful renewal instead of creating more BI sessions.
            if state.token and (failed_token is None or state.token != failed_token):
                return state
            if asyncio.get_running_loop().time() < state.retry_after:
                raise AuthenticationError()
            state.token = ""
            state.login_response = {}
            try:
                challenge = await self._login_json({"cmd": "login"})
                token = challenge.get("session", "")
                if not isinstance(token, str) or not SESSION_RE.fullmatch(token):
                    raise AuthenticationError()
                # Blue Iris's documented challenge protocol, also used by UI3.
                answer = hashlib.md5(
                    (self.username + ":" + token + ":" + self.password).encode("utf-8"),
                    usedforsecurity=False,
                ).hexdigest()
                result = await self._login_json({"cmd": "login", "session": token, "response": answer})
                data = result.get("data")
                actual_token = result.get("session", token)
                if (result.get("result") != "success" or not isinstance(data, dict)
                        or not isinstance(actual_token, str)
                        or not SESSION_RE.fullmatch(actual_token)):
                    raise AuthenticationError()
                validate_permissions(data)
                state.token = actual_token
                state.login_response = result
                state.retry_after = 0
                return state
            except asyncio.CancelledError:
                raise
            except AuthenticationError:
                state.retry_after = asyncio.get_running_loop().time() + 5
                raise
            except (ClientError, TimeoutError, json.JSONDecodeError, UnicodeDecodeError):
                state.retry_after = asyncio.get_running_loop().time() + 5
                raise CannotConnect() from None
            except Exception:
                state.retry_after = asyncio.get_running_loop().time() + 5
                raise AuthenticationError() from None

    async def forget(self, user_id):
        state = self.users[user_id]
        async with state.lock:
            # Do not create a new login merely to implement UI3's local logout.
            # The orphaned BI session expires normally; other HA users retain
            # their own sessions. HA sign-out is what removes viewer access.
            state.token = ""
            state.login_response = {}
            state.retry_after = 0
        return state

    async def reject(self, user_id, token):
        """Bound repeated failures without invalidating a concurrent renewal."""
        state = self.users[user_id]
        async with state.lock:
            if state.token == token:
                state.token = ""
                state.login_response = {}
                state.retry_after = asyncio.get_running_loop().time() + 5
        raise AuthenticationError()


def validate_path(raw_path):
    path = raw_path.split("?", 1)[0]
    for _ in range(5):
        if not path.startswith("/") or path.startswith("//") or "\\" in path:
            raise web.HTTPBadRequest(text="Invalid request path.")
        if any(part in (".", "..") for part in path.split("/")):
            raise web.HTTPBadRequest(text="Invalid request path.")
        if any(ord(c) < 32 or ord(c) == 127 for c in path):
            raise web.HTTPBadRequest(text="Invalid request path.")
        decoded = unquote(path)
        if decoded == path:
            return
        path = decoded
    # Do not accept a final decoded form that has not been validated.
    raise web.HTTPBadRequest(text="Invalid request path.")


async def read_only_request(request, raw_path):
    path = unquote(urlsplit(raw_path).path)
    """Validate the complete operation before login or any upstream request."""
    if request.headers.get("Upgrade"):
        raise web.HTTPForbidden(text="Only read-only viewer requests are supported.")
    if path == "/json" and request.method == "POST":
        try:
            payload = json.loads(await request.read())
        except (ValueError, UnicodeDecodeError):
            raise web.HTTPBadRequest(text="A JSON viewer request is required.") from None
        if not isinstance(payload, dict) or not isinstance(payload.get("cmd"), str):
            raise web.HTTPBadRequest(text="A JSON viewer request is required.")
        allowed = READ_COMMAND_FIELDS.get(payload["cmd"])
        if allowed is None or set(payload) - allowed:
            raise web.HTTPForbidden(text="This viewer allows live and recorded viewing only.")
        # UI3 sometimes asks to clear the new-alert counter while reading the
        # camera list. Keep the read, without its optional side effect.
        payload.pop("reset", None)
        return payload
    if request.method not in {"GET", "HEAD"}:
        raise web.HTTPMethodNotAllowed(request.method, ["GET", "HEAD", "POST"])
    if path in {"/", "/ui3.htm", "/login.htm", "/timeout.htm", "/favicon.ico", "/ui3serviceworker.js"} or path.startswith(("/ui3/", "/applet/")):
        allowed_query = None  # UI3's navigation and static cache keys.
    elif path == "/time/set":
        allowed_query = {"session", "opaque", "pos", "speed", "jump"}
    elif path.startswith("/time/"):
        allowed_query = MEDIA_QUERY_FIELDS | {"opaque", "jpeg", "isolate", "jump", "skipdeadair"}
    elif path.startswith(("/image/", "/video/", "/file/clips/", "/h264/")):
        allowed_query = MEDIA_QUERY_FIELDS
    elif path.startswith("/alerts/@"):
        allowed_query = {"session", "fulljpeg"}
    elif path.startswith("/thumbs/@"):
        allowed_query = {"session"}
    else:
        raise web.HTTPForbidden(text="This viewer allows live and recorded viewing only.")
    query_keys = {key for key, _ in parse_qsl(urlsplit(raw_path).query, keep_blank_values=True)}
    if (query_keys & {"user", "pw", "password", "username", "response"}
            or (allowed_query is not None and query_keys - allowed_query)):
        raise web.HTTPForbidden(text="This viewer allows live and recorded viewing only.")
    return None


def upstream_headers(request, token):
    blocked = HOP_HEADERS | {
        "host", "authorization", "cookie", "origin", "referer", "accept-encoding",
        "content-length", "content-encoding",
        "x-ha-access", "x-supervisor-token", "x-real-ip", "forwarded",
    }
    blocked |= {x.strip().lower() for x in request.headers.get("Connection", "").split(",")}
    headers = CIMultiDict()
    for name, value in request.headers.items():
        lower = name.lower()
        if lower in blocked or lower.startswith(("x-ingress-", "x-remote-", "x-forwarded-", "sec-websocket-")):
            continue
        headers.add(name, value)
    # Browser cookies, credentials and tokens never choose the BI identity.
    headers["Cookie"] = "session=" + token
    headers["Accept-Encoding"] = "identity"
    return headers


def rewrite_html(body, prefix, state=None, upstream_token=None, base_url=None):
    # Blue Iris serves Windows CRLF. Normalize before multiline-anchored
    # replacements so the otherwise-unmatched carriage return cannot leave the
    # original root path in either the UI3 page or its login page.
    text = body.decode("utf-8").replace("\r\n", "\n")
    base = json.dumps(prefix + "/")
    # Installed BI 6.1.4.13 substitutes '/' into both of these variables.
    text = re.sub(r'(?m)^([ \t]*)var appPath_raw\s*=\s*[^\r\n]*$',
                  lambda m: m[1] + "var appPath_raw = " + base + ";", text)
    # Only the login page's literal virtual-directory initializer. Leave UI3's
    # function-local appPath builders and their slash normalization unchanged.
    text = re.sub(r'(?m)^([ \t]*)var appPath\s*=\s*"/"\s*\+\s*"[^"\r\n]*"\.replace\([^\r\n]*$',
                  lambda m: m[1] + "var appPath = " + json.dumps(prefix) + ";", text)
    # Request a proxy-local overrides file even when BI has none. Preserve the
    # upstream generation in the cache key when it does have custom overrides.
    text = re.sub(r'(?m)^([ \t]*)var override_js_time\s*=\s*([^;\r\n]+);[^\r\n]*$',
                  lambda m: m[1] + 'var override_js_time = "ha-playback-v1-" + ' + m[2] + ";", text)
    # Keep any literal root-relative page resources in the same ingress route.
    base_path = URL(base_url).path.rstrip("/") if base_url else ""

    def resource_url(match):
        path = match[2]
        if base_path and (path == base_path or path.startswith(base_path + "/")):
            path = path[len(base_path):] or "/"
        return match[1] + prefix + path

    text = re.sub(r'(?i)(\b(?:src|href|action)\s*=\s*[\"\'])(/(?!/)[^\"\']*)',
                  resource_url, text)
    if state:
        # UI3's bootstrap token is compatibility state only. It cannot be used
        # on Blue Iris directly and is never trusted by this proxy either.
        text = text.replace(upstream_token or state.token, state.public_token)
        text = re.sub(r'(?m)^([ \t]*)var local_bi_session\s*=\s*[^\r\n]*$',
                      lambda m: m[1] + "var local_bi_session = " + json.dumps(state.public_token) + ";", text)
    return text.encode("utf-8")


def rewrite_location(value, prefix, state=None, upstream_token=None, base_url=None, current_path="/"):
    try:
        if not base_url or "\\" in value or any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError
        original = urlsplit(value)
        if value.startswith("//") or original.username is not None:
            raise ValueError
        validate_path("/" + original.path.lstrip("/"))
        expected = URL(base_url)
        resolved = URL(urljoin(base_url + current_path, value))
        if resolved.origin() != expected.origin() or resolved.user is not None:
            raise ValueError
        base_path = expected.path.rstrip("/")
        path = resolved.raw_path
        if base_path:
            raw_base = expected.raw_path.rstrip("/")
            if path != raw_base and not path.startswith(raw_base + "/"):
                raise ValueError
            path = path[len(raw_base):] or "/"
        validate_path(path)
        result = prefix + path
        if resolved.raw_query_string:
            result += "?" + resolved.raw_query_string
        if resolved.raw_fragment:
            result += "#" + resolved.raw_fragment
        if state and upstream_token:
            result = result.replace(upstream_token, state.public_token)
        return result
    except (TypeError, ValueError, web.HTTPException):
        raise web.HTTPBadGateway(text="Blue Iris returned an invalid redirect.") from None


def rewrite_cookie(value, prefix, secure, public_token=None):
    cookie = SimpleCookie()
    cookie.load(value)
    result = []
    for name, morsel in cookie.items():
        # Blue Iris uses only this cookie for its web session. Do not let an
        # upstream response introduce cookies elsewhere on Home Assistant.
        if name != "session":
            continue
        if public_token is not None:
            morsel.set(name, public_token, public_token)
        morsel["domain"] = ""
        morsel["path"] = prefix + "/"
        morsel["samesite"] = "Lax"
        morsel["secure"] = secure
        # Do not force HttpOnly: BI's own JavaScript can read the session cookie.
        result.append(morsel.OutputString())
    return result


def browser_cookie(state, prefix, secure):
    return rewrite_cookie("session=" + state.public_token, prefix, secure)[0]


def response_headers(upstream, prefix, secure, state, upstream_token, transformed=False, base_url=None, current_path="/"):
    blocked = HOP_HEADERS | {"set-cookie"}
    blocked |= {x.strip().lower() for x in upstream.headers.get("Connection", "").split(",")}
    if transformed:
        blocked |= {"content-length", "content-encoding", "etag", "content-md5"}
    headers = CIMultiDict()
    for name, value in upstream.headers.items():
        if name.lower() in blocked:
            continue
        if name.lower() == "location":
            value = rewrite_location(value, prefix, state, upstream_token, base_url, current_path)
        if name.lower() == "service-worker-allowed":
            value = prefix + "/"
        if upstream_token:
            value = value.replace(upstream_token, state.public_token)
        headers.add(name, value)
    # Never pass any server session cookie to the browser, including a new
    # challenge cookie returned after an upstream expiry.
    headers.add("Set-Cookie", browser_cookie(state, prefix, secure))
    headers["Cache-Control"] = "private, no-store"
    headers["Referrer-Policy"] = "same-origin"
    headers["X-Content-Type-Options"] = "nosniff"
    # SAMEORIGIN is retained: the browser sees the Home Assistant origin.
    return headers


async def read_small_response(upstream, limit=MAX_HTML_BYTES):
    chunks = []
    total = 0
    async for chunk in upstream.content.iter_chunked(64 * 1024):
        total += len(chunk)
        if total > limit:
            raise web.HTTPBadGateway(text="Blue Iris page is unexpectedly large.")
        chunks.append(chunk)
    data = b"".join(chunks)
    encoding = upstream.headers.get("Content-Encoding", "").lower()
    if encoding in {"gzip", "deflate"}:
        decoder = zlib.decompressobj(16 + zlib.MAX_WBITS if encoding == "gzip" else zlib.MAX_WBITS)
        data = decoder.decompress(data, limit + 1)
        if not decoder.eof or decoder.unconsumed_tail or decoder.unused_data:
            raise web.HTTPBadGateway(text="Blue Iris page encoding exceeds its limit or is invalid.")
    elif encoding and encoding != "identity":
        raise web.HTTPBadGateway(text="Unsupported Blue Iris page encoding.")
    if len(data) > limit:
        raise web.HTTPBadGateway(text="Blue Iris page is unexpectedly large.")
    return data


def upstream_url(raw_path, token, base_url):
    parts = urlsplit(raw_path)
    query = []
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        if key == "session":
            value = token
        elif key == "audio":
            value = "0"  # The dedicated viewing account has no audio/talk grant.
        query.append((key, value))
    return URL(base_url + parts.path + ("?" + urlencode(query) if query else ""), encoded=True)


def public_json(value, state, upstream_token):
    if isinstance(value, dict):
        return {key: state.public_token if key == "session" else public_json(item, state, upstream_token)
                for key, item in value.items()}
    if isinstance(value, list):
        return [public_json(item, state, upstream_token) for item in value]
    if isinstance(value, str) and upstream_token:
        return value.replace(upstream_token, state.public_token)
    return value


def json_response(value, state, prefix, secure, status=200, headers=None, upstream_token=None):
    outgoing = CIMultiDict(headers or {})
    outgoing["Content-Type"] = "application/json; charset=utf-8"
    outgoing["Cache-Control"] = "private, no-store"
    if "Set-Cookie" not in outgoing:
        outgoing.add("Set-Cookie", browser_cookie(state, prefix, secure))
    body = json.dumps(public_json(value, state, upstream_token or state.token), separators=(",", ":")).encode()
    return web.Response(status=status, headers=outgoing, body=body)


def authentication_rejected(upstream):
    if upstream.status in (401, 403):
        return True
    if upstream.status in (301, 302, 303, 307, 308):
        return urlsplit(upstream.headers.get("Location", "")).path.lower().endswith(("/login.htm", "/timeout.htm"))
    return False


def invalid_session(value):
    return (isinstance(value, dict) and value.get("result") == "fail"
            and isinstance(value.get("data"), dict)
            and str(value["data"].get("reason", "")).strip().casefold() == "invalid session")


def is_login_html(body):
    # Installed BI also returns its login page with HTTP 200 at /ui3.htm
    # after session expiry, without a Location header. Its challenge token
    # must not be served as though it were the authenticated viewer page.
    return (re.search(rb"\bvar\s+existingSession\s*=", body) is not None
            and re.search(rb"\bvar\s+authStatus\s*=", body) is not None
            and re.search(rb"\bvar\s+local_bi_session\s*=", body) is None)


def login_destination(request, prefix):
    # A stale UI3 tab may navigate to its login or timeout page. Route it back
    # through automatic server-side login, retaining only a valid UI3 target.
    page = request.query.get("page", VIEWER_ENTRY)
    parts = urlsplit(page)
    if parts.scheme or parts.netloc:
        raise web.HTTPBadRequest(text="Invalid viewer destination.")
    path = parts.path
    if path.startswith(prefix + "/"):
        path = path[len(prefix):]
    if path.lstrip("/") != "ui3.htm":
        return prefix + VIEWER_ENTRY
    query = [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True)
             if key not in {"session", "user", "pw", "password", "username", "response", "autologin"}]
    return prefix + "/ui3.htm" + ("?" + urlencode(query) if query else "")


class BlueIrisProxy:
    """Protocol engine. Call only after the HA viewer lease is authorized."""

    def __init__(self, session, upstream_url, username, password, user_ids):
        self.session = session
        self.upstream_url = normalize_url(upstream_url)
        self.auth = BlueIrisAuth(session, self.upstream_url, username, password, user_ids)

    async def handle(self, request, *, prefix, raw_path, user_id, secure=False):
        validate_path(raw_path)
        path = unquote(urlsplit(raw_path).path)
        payload = await read_only_request(request, raw_path)
        if user_id not in self.auth.users:
            raise web.HTTPForbidden(text="This account cannot open the viewer.")
        if path == "/":
            raise web.HTTPFound(location=prefix + VIEWER_ENTRY)

        session = self.session
        auth = self.auth
        response = None
        try:
            if payload and payload["cmd"] == "logout":
                state = await auth.forget(user_id)
                return json_response({"result": "success"}, state, prefix, secure)
            state = await auth.ensure(user_id)
            if path in {"/login.htm", "/timeout.htm"}:
                raise web.HTTPFound(location=login_destination(request, prefix))
            if payload and payload["cmd"] == "login":
                # UI3 asks for user/camera capabilities during bootstrap. A browser
                # challenge response or stored admin login must never switch users.
                return json_response(state.login_response, state, prefix, secure)

            for attempt in range(2):
                token = state.token
                headers = upstream_headers(request, token)
                url = upstream_url(raw_path, token, self.upstream_url)
                body = None
                if payload:
                    body = json.dumps(payload | {"session": token}, separators=(",", ":")).encode()
                    headers["Content-Type"] = "text/plain; charset=utf-8"
                async with session.request(request.method, url, headers=headers, data=body,
                                           allow_redirects=False) as upstream:
                    if authentication_rejected(upstream):
                        upstream.release()
                        if attempt == 0:
                            state = await auth.ensure(user_id, failed_token=token)
                            continue
                        await auth.reject(user_id, token)
                    if payload:
                        encoded = await read_small_response(upstream, MAX_JSON_BYTES)
                        value = (await asyncio.to_thread(json.loads, encoded) if len(encoded) > 256 * 1024
                                 else json.loads(encoded))
                        if invalid_session(value):
                            if attempt == 0:
                                state = await auth.ensure(user_id, failed_token=token)
                                continue
                            await auth.reject(user_id, token)
                        outgoing = response_headers(upstream, prefix, secure, state, token, transformed=True, base_url=self.upstream_url, current_path=raw_path)
                        return json_response(value, state, prefix, secure, upstream.status, outgoing, token)
                    if (request.method == "GET" and path == "/ui3/ui3-local-overrides.js"
                            and upstream.status in (200, 404)):
                        original = await read_small_response(upstream) if upstream.status == 200 else b""
                        outgoing = response_headers(upstream, prefix, secure, state, token, transformed=True, base_url=self.upstream_url, current_path=raw_path)
                        outgoing["Content-Type"] = "text/javascript; charset=utf-8"
                        outgoing["Cache-Control"] = "private, no-store"
                        return web.Response(status=200, headers=outgoing, body=original + LATEST_OVERRIDE)
                    is_html = (request.method != "HEAD" and upstream.status == 200 and
                               (path.lower().endswith((".htm", ".html")) or
                                upstream.headers.get("Content-Type", "").lower().startswith("text/html")))
                    if is_html:
                        original = await read_small_response(upstream)
                        if is_login_html(original):
                            if attempt == 0:
                                state = await auth.ensure(user_id, failed_token=token)
                                continue
                            await auth.reject(user_id, token)
                        data = rewrite_html(original, prefix, state, token, self.upstream_url)
                        outgoing = response_headers(upstream, prefix, secure, state, token, transformed=True, base_url=self.upstream_url, current_path=raw_path)
                        outgoing["Content-Type"] = "text/html; charset=utf-8"
                        outgoing["Cache-Control"] = "private, no-store"
                        return web.Response(status=upstream.status, headers=outgoing, body=data)
                    if request.method == "GET" and path.lower().endswith(".m3u8") and upstream.status == 200:
                        data = (await read_small_response(upstream)).decode("utf-8").replace(token, state.public_token)
                        def playlist_url(value):
                            return rewrite_location(value, prefix, state, token, self.upstream_url, raw_path)
                        lines = [playlist_url(line.strip()) if line.strip() and not line.startswith("#") else line
                                 for line in data.splitlines()]
                        data = "\n".join(lines) + "\n"
                        data = re.sub(r'(URI=")([^\"]+)', lambda match: match[1] + playlist_url(match[2]), data)
                        outgoing = response_headers(upstream, prefix, secure, state, token, transformed=True, base_url=self.upstream_url, current_path=raw_path)
                        return web.Response(status=200, headers=outgoing, body=data.encode())
                    outgoing = response_headers(upstream, prefix, secure, state, token, base_url=self.upstream_url, current_path=raw_path)
                    response = web.StreamResponse(status=upstream.status, headers=outgoing)
                    await response.prepare(request)
                    if request.method != "HEAD":
                        async for chunk in upstream.content.iter_chunked(64 * 1024):
                            await response.write(chunk)
                    await response.write_eof()
                    return response
        except AuthenticationError:
            LOG.warning("Blue Iris viewing account could not authenticate.")
            raise web.HTTPServiceUnavailable(text="Blue Iris Viewer is temporarily unavailable. Check its viewing account configuration.") from None
        except web.HTTPException:
            raise
        except asyncio.CancelledError:
            if response is not None and response.prepared and request.transport:
                request.transport.close()
            raise
        except ConnectionResetError:
            raise
        except Exception as error:
            # Never log cookies, token-bearing URLs, POST bodies, or exception text.
            LOG.warning("Blue Iris request failed (%s)", type(error).__name__)
            if response is not None and response.prepared:
                if request.transport:
                    request.transport.close()
                return response
            raise web.HTTPBadGateway(text="Blue Iris is temporarily unavailable.") from None
