"""Ephemeral viewer leases bound to real Home Assistant login sessions.

No HA imports: an AuthManager-compatible object and its request policy callback
are injected by the HTTP adapter. Cookies are random, kept only as SHA-256 keys
in memory, and are never valid as HA or Blue Iris authentication tokens.
"""

import asyncio
from contextlib import contextmanager
from dataclasses import dataclass, field
import hashlib
import hmac
import re
import secrets
import time

from yarl import URL

COOKIE_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")


class SessionDenied(Exception):
    """The viewer lease or its current HA authorization is invalid."""


@dataclass(repr=False)
class ViewerLease:
    key: str
    viewer_key: str
    user_id: str
    refresh_token_id: str
    expires_at: float
    active: bool = True
    timer: asyncio.TimerHandle | None = None
    unsubscribe: object = None
    tasks: set = field(default_factory=set)


def check_same_origin(request, *, require_ajax=False):
    """Use HA's processed origin; never interpret forwarding headers here."""
    sites = request.headers.getall("Sec-Fetch-Site", [])
    if len(sites) > 1 or (sites and sites[0] not in {"same-origin", "none"}):
        raise SessionDenied()
    origins = request.headers.getall("Origin", [])
    if len(origins) > 1:
        raise SessionDenied()
    try:
        expected = request.url.origin()
        if origins and (origins[0] == "null" or URL(origins[0]).origin() != expected):
            raise SessionDenied()
        referer = request.headers.get("Referer")
        if referer and URL(referer).origin() != expected:
            raise SessionDenied()
    except (TypeError, ValueError):
        raise SessionDenied() from None
    if require_ajax and not origins and request.headers.get("X-Requested-With") != "XMLHttpRequest":
        raise SessionDenied()


class ViewerSessionStore:
    """Maintain short leases while preserving HA revocation and user policy."""

    def __init__(self, auth, allowed_user_ids, user_not_allowed, ttl=300):
        if not allowed_user_ids or ttl <= 0:
            raise ValueError("Explicit users and a positive lease duration are required.")
        self.auth = auth
        self.allowed_user_ids = frozenset(allowed_user_ids)
        self.user_not_allowed = user_not_allowed
        self.ttl = ttl
        self.leases = {}
        self.viewer_keys = {}
        self.capability_secret = secrets.token_bytes(32)
        self.closed = False

    @staticmethod
    def _key(cookie):
        if not isinstance(cookie, str) or not COOKIE_RE.fullmatch(cookie):
            return None
        return hashlib.sha256(cookie.encode("ascii")).hexdigest()

    def viewer_capability(self, cookie):
        """Separate read-only frame capability; never expose the renewal cookie."""
        return hmac.new(self.capability_secret, cookie.encode("ascii"), hashlib.sha256).hexdigest()

    async def authorize_viewer(self, capability, request):
        if not isinstance(capability, str) or not re.fullmatch(r"[0-9a-f]{64}", capability):
            raise SessionDenied()
        key = self.viewer_keys.get(hashlib.sha256(capability.encode("ascii")).hexdigest())
        return await self._authorize_key(key, request)

    async def _validate_binding(self, user_id, refresh_token_id, request):
        if self.closed or user_id not in self.allowed_user_ids:
            raise SessionDenied()
        token = self.auth.async_get_refresh_token(refresh_token_id)
        if token is None or token.user.id != user_id:
            raise SessionDenied()
        user = await self.auth.async_get_user(user_id)
        if (user is None or not user.is_active or user.system_generated
                or token.user.id != user.id
                or (token.expire_at is not None and token.expire_at <= time.time())):
            raise SessionDenied()
        # A request that separately carries an HA bearer identity must agree
        # with its viewer cookie; it may never borrow another user's lease.
        authenticated_user = request.get("hass_user")
        if authenticated_user is not None and authenticated_user.id != user_id:
            raise SessionDenied()
        authenticated_token = request.get("hass_refresh_token_id")
        if authenticated_token is not None and authenticated_token != refresh_token_id:
            raise SessionDenied()
        try:
            self.auth.async_validate_refresh_token(token, request.remote)
            if self.user_not_allowed(user, request):
                raise SessionDenied()
        except Exception:
            raise SessionDenied() from None
        # Check again after the async user lookup: revocation or entry unload
        # may have happened while that lookup yielded control.
        if self.closed or self.auth.async_get_refresh_token(refresh_token_id) is not token:
            raise SessionDenied()

    def _renew(self, lease):
        if lease.timer is not None:
            lease.timer.cancel()
        lease.expires_at = time.monotonic() + self.ttl
        lease.timer = asyncio.get_running_loop().call_later(self.ttl, self._revoke_key, lease.key)

    async def issue(self, user_id, refresh_token_id, request, old_cookie=None):
        old_key = self._key(old_cookie)
        old = self.leases.get(old_key)
        if old and (old.user_id != user_id or old.refresh_token_id != refresh_token_id
                    or old.expires_at <= time.monotonic()):
            self._revoke_key(old_key)
            old = None
        try:
            await self._validate_binding(user_id, refresh_token_id, request)
        except SessionDenied:
            if old_key:
                self._revoke_key(old_key)
            raise
        if old and old.active and self.leases.get(old.key) is old:
            self._renew(old)
            return old_cookie, old
        if len(self.leases) >= 128:
            raise SessionDenied()
        cookie = secrets.token_urlsafe(32)
        key = self._key(cookie)
        viewer_key = hashlib.sha256(self.viewer_capability(cookie).encode("ascii")).hexdigest()
        lease = ViewerLease(key, viewer_key, user_id, refresh_token_id, 0)
        self.viewer_keys[viewer_key] = key
        self.leases[key] = lease

        def revoked_by_ha():
            # HA iterates the actual callback set when revoking a token.
            # Unsubscribing from that same set here would mutate the iterator.
            self._revoke_key(key, unsubscribe=False)

        lease.unsubscribe = self.auth.async_register_revoke_token_callback(refresh_token_id, revoked_by_ha)
        self._renew(lease)
        return cookie, lease

    async def authorize(self, cookie, request):
        return await self._authorize_key(self._key(cookie), request)

    async def _authorize_key(self, key, request):
        lease = self.leases.get(key)
        if self.closed or lease is None or not lease.active or lease.expires_at <= time.monotonic():
            if key:
                self._revoke_key(key)
            raise SessionDenied()
        try:
            await self._validate_binding(lease.user_id, lease.refresh_token_id, request)
        except SessionDenied:
            self._revoke_key(key)
            raise
        if (not lease.active or self.leases.get(key) is not lease
                or lease.expires_at <= time.monotonic()):
            self._revoke_key(key)
            raise SessionDenied()
        return lease

    def _revoke_key(self, key, *, unsubscribe=True):
        lease = self.leases.pop(key, None)
        if lease is None:
            return
        self.viewer_keys.pop(lease.viewer_key, None)
        lease.active = False
        if lease.timer is not None:
            lease.timer.cancel()
            lease.timer = None
        callback = lease.unsubscribe
        lease.unsubscribe = None
        if unsubscribe and callback is not None:
            callback()
        for task in tuple(lease.tasks):
            task.cancel()
        lease.tasks.clear()

    def revoke(self, cookie):
        self._revoke_key(self._key(cookie))

    def revoke_user(self, user_id):
        for key, lease in tuple(self.leases.items()):
            if lease.user_id == user_id:
                self._revoke_key(key)

    @contextmanager
    def track(self, lease):
        if (self.closed or not lease.active or self.leases.get(lease.key) is not lease
                or lease.expires_at <= time.monotonic()):
            raise SessionDenied()
        task = asyncio.current_task()
        if task is None:
            raise SessionDenied()
        lease.tasks.add(task)
        try:
            yield
        finally:
            lease.tasks.discard(task)

    def close(self):
        self.closed = True
        for key in tuple(self.leases):
            self._revoke_key(key)


def check_viewer_origin(request):
    """Capability routes permit opaque frames, never arbitrary web origins.

    Origin:null is not authentication. The separate frame capability and its
    current HA binding are required by the caller for every request/preflight.
    Images/navigation may omit Origin; they still require the capability.
    Bootstrap continues to use the stricter check_same_origin policy.
    """
    origins = request.headers.getall("Origin", [])
    sites = request.headers.getall("Sec-Fetch-Site", [])
    if len(origins) > 1 or len(sites) > 1:
        raise SessionDenied()
    if sites and sites[0] not in {"same-origin", "none", "cross-site"}:
        raise SessionDenied()
    if origins and origins != ["null"]:
        try:
            if URL(origins[0]).origin() != request.url.origin():
                raise SessionDenied()
        except (TypeError, ValueError):
            raise SessionDenied() from None
    if request.method in {"POST", "OPTIONS"} and origins != ["null"]:
        raise SessionDenied()
