"""Independent lease/revocation tests using HA-compatible synthetic objects.

This suite deliberately does not pretend to start Home Assistant. The fake
AuthManager mirrors its synchronous token lookup, provider validation and
revocation callback behavior; HTTP integration tests cover actual HA separately.
"""

import asyncio
from collections import defaultdict
from types import SimpleNamespace
import time
import unittest

from multidict import CIMultiDict
from yarl import URL

from _loader import load_module

sessions = load_module("sessions")

ALLOWED = "00000000000000000000000000000011"
SECOND = "00000000000000000000000000000012"
EXCLUDED = "00000000000000000000000000000013"
REFRESH = "synthetic-refresh-record-one"
SECOND_REFRESH = "synthetic-refresh-record-two"


class FakeAuth:
    def __init__(self):
        self.users = {}
        self.tokens = {}
        self.callbacks = defaultdict(set)
        self.validations = []
        self.rejected = set()

    def add(self, user_id, token_id):
        user = SimpleNamespace(id=user_id, is_active=True, system_generated=False,
                               local_only=False, is_admin=False)
        token = SimpleNamespace(id=token_id, user=user, expire_at=time.time() + 3600,
                                token_type="normal", credential=None)
        self.users[user_id] = user
        self.tokens[token_id] = token
        return user, token

    async def async_get_user(self, user_id):
        return self.users.get(user_id)

    def async_get_refresh_token(self, token_id):
        return self.tokens.get(token_id)

    def async_validate_refresh_token(self, token, remote_ip=None):
        self.validations.append((token.id, remote_ip))
        if token.id in self.rejected:
            raise RuntimeError("synthetic provider diagnostic must remain private")

    def async_register_revoke_token_callback(self, token_id, callback):
        callbacks = self.callbacks[token_id]
        callbacks.add(callback)

        def unsubscribe():
            callbacks.remove(callback)

        return unsubscribe

    def revoke(self, token_id):
        self.tokens.pop(token_id, None)
        callbacks = self.callbacks.pop(token_id, ())
        # HA iterates its popped set directly. A callback that unsubscribes
        # itself here would mutate that set during iteration and raise.
        for callback in callbacks:
            callback()


def request(remote="127.0.0.1", **extra):
    class Request(dict):
        pass

    incoming = Request()
    incoming.remote = remote
    incoming.headers = CIMultiDict()
    incoming.url = URL("https://ha.synthetic.invalid:8123/api/blueiris_viewer/entry/session")
    incoming.__dict__.update(extra)
    return incoming


def user_not_allowed(user, incoming):
    if not user.is_active:
        return "inactive"
    if user.local_only and incoming.remote != "127.0.0.1":
        return "local-only"
    return None


class ViewerSessions(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.auth = FakeAuth()
        self.user, self.token = self.auth.add(ALLOWED, REFRESH)
        self.second_user, self.second_token = self.auth.add(SECOND, SECOND_REFRESH)
        self.excluded_user, self.excluded_token = self.auth.add(EXCLUDED, "synthetic-excluded-refresh")
        self.store = sessions.ViewerSessionStore(self.auth, {ALLOWED, SECOND}, user_not_allowed, ttl=300)
        self.tasks = []

    async def asyncTearDown(self):
        self.store.close()
        for task in self.tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)

    async def issue(self, **kwargs):
        return await self.store.issue(ALLOWED, REFRESH, request(), **kwargs)

    async def assert_denied(self, awaitable):
        with self.assertRaises(sessions.SessionDenied) as caught:
            await awaitable
        self.assertNotIn("synthetic provider diagnostic", str(caught.exception))

    async def tracking_task(self, lease):
        entered = asyncio.Event()

        async def stream():
            with self.store.track(lease):
                entered.set()
                await asyncio.Event().wait()

        task = asyncio.create_task(stream())
        self.tasks.append(task)
        await asyncio.wait_for(entered.wait(), 1)
        return task

    async def assert_cancelled(self, task):
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(task, 1)
        self.assertTrue(task.cancelled())

    async def test_allowed_user_gets_opaque_lease_bound_to_refresh_record(self):
        cookie, lease = await self.issue()
        self.assertGreaterEqual(len(cookie), 32)
        self.assertNotIn(ALLOWED, cookie)
        self.assertNotIn(REFRESH, cookie)
        self.assertEqual(lease.user_id, ALLOWED)
        self.assertEqual(lease.refresh_token_id, REFRESH)
        self.assertIs(await self.store.authorize(cookie, request()), lease)
        self.assertNotIn(cookie, repr(lease))
        self.assertIn((REFRESH, "127.0.0.1"), self.auth.validations)

    async def test_bootstrap_rejects_missing_wrong_owner_and_excluded_tokens(self):
        for user_id, refresh_id in [
            (ALLOWED, "missing"), (ALLOWED, None), (ALLOWED, SECOND_REFRESH),
            (EXCLUDED, self.excluded_token.id), ("invented-user", REFRESH),
        ]:
            await self.assert_denied(self.store.issue(user_id, refresh_id, request()))
        self.user.is_active = False
        await self.assert_denied(self.issue())

    async def test_missing_random_and_malformed_cookie_are_denied(self):
        for cookie in [None, "", "invented-cookie", "x" * 5000]:
            await self.assert_denied(self.store.authorize(cookie, request()))

    async def test_user_disable_and_token_disappearance_invalidate_existing_lease(self):
        cookie, _ = await self.issue()
        self.user.is_active = False
        await self.assert_denied(self.store.authorize(cookie, request()))
        self.user.is_active = True
        cookie, _ = await self.issue()
        self.auth.tokens.pop(REFRESH)
        await self.assert_denied(self.store.authorize(cookie, request()))

    async def test_local_only_restriction_is_rechecked_for_each_request(self):
        self.user.local_only = True
        cookie, _ = await self.issue()
        await self.assert_denied(self.store.authorize(cookie, request(remote="203.0.113.10")))
        await self.assert_denied(self.store.issue(ALLOWED, REFRESH, request(remote="203.0.113.10")))

    async def test_provider_rejection_and_refresh_expiry_fail_closed(self):
        cookie, _ = await self.issue()
        self.auth.rejected.add(REFRESH)
        await self.assert_denied(self.store.authorize(cookie, request()))
        self.auth.rejected.clear()
        cookie, _ = await self.issue()
        self.token.expire_at = time.time() - 1
        await self.assert_denied(self.store.authorize(cookie, request()))
        await self.assert_denied(self.issue())

    async def test_refresh_revocation_invalidates_all_its_leases_only(self):
        first, _ = await self.issue()
        another, _ = await self.issue()
        second, second_lease = await self.store.issue(SECOND, SECOND_REFRESH, request())
        self.auth.revoke(REFRESH)
        await self.assert_denied(self.store.authorize(first, request()))
        await self.assert_denied(self.store.authorize(another, request()))
        self.assertIs(await self.store.authorize(second, request()), second_lease)

    async def test_refresh_revocation_cancels_an_active_stream(self):
        cookie, lease = await self.issue()
        task = await self.tracking_task(lease)
        self.auth.revoke(REFRESH)
        await self.assert_cancelled(task)
        await self.assert_denied(self.store.authorize(cookie, request()))

    async def test_explicit_browser_lease_revocation_cancels_its_stream_only(self):
        cookie, lease = await self.issue()
        other_cookie, other = await self.store.issue(SECOND, SECOND_REFRESH, request())
        task = await self.tracking_task(lease)
        other_task = await self.tracking_task(other)
        self.store.revoke(cookie)
        await self.assert_cancelled(task)
        self.assertFalse(other_task.done())
        self.assertIs(await self.store.authorize(other_cookie, request()), other)

    async def test_close_on_config_unload_cancels_streams_and_prevents_reuse(self):
        cookie, lease = await self.issue()
        task = await self.tracking_task(lease)
        self.store.close()
        await self.assert_cancelled(task)
        await self.assert_denied(self.store.authorize(cookie, request()))
        await self.assert_denied(self.issue())
        self.assertTrue(all(not values for values in self.auth.callbacks.values()))

    async def test_renewal_and_account_switch_do_not_leave_the_previous_browser_lease(self):
        old_cookie, _ = await self.issue()
        new_cookie, new = await self.store.issue(SECOND, SECOND_REFRESH, request(), old_cookie=old_cookie)
        self.assertNotEqual(old_cookie, new_cookie)
        await self.assert_denied(self.store.authorize(old_cookie, request()))
        self.assertEqual((await self.store.authorize(new_cookie, request())).user_id, SECOND)
        self.assertEqual(new.user_id, SECOND)

    async def test_same_identity_renewal_extends_without_interrupting_video(self):
        cookie, lease = await self.issue()
        original_expiry = lease.expires_at
        task = await self.tracking_task(lease)
        renewed_cookie, renewed = await self.issue(old_cookie=cookie)
        self.assertEqual(renewed_cookie, cookie)
        self.assertIs(renewed, lease)
        self.assertGreater(renewed.expires_at, original_expiry)
        self.assertFalse(task.done())

    async def test_separate_ha_bearer_identity_cannot_borrow_another_users_cookie(self):
        cookie, _ = await self.issue()
        incoming = request()
        incoming["hass_user"] = self.second_user
        incoming["hass_refresh_token_id"] = SECOND_REFRESH
        await self.assert_denied(self.store.authorize(cookie, incoming))
        cookie, _ = await self.issue()
        incoming = request()
        incoming["hass_user"] = self.user
        incoming["hass_refresh_token_id"] = "different-session-of-same-user"
        await self.assert_denied(self.store.authorize(cookie, incoming))

    async def test_switch_to_excluded_identity_revokes_previous_browser_lease(self):
        cookie, lease = await self.issue()
        task = await self.tracking_task(lease)
        await self.assert_denied(self.store.issue(
            EXCLUDED, self.excluded_token.id, request(), old_cookie=cookie,
        ))
        await self.assert_cancelled(task)
        await self.assert_denied(self.store.authorize(cookie, request()))

    async def test_lease_timeout_cancels_a_long_running_stream(self):
        self.store.close()
        self.store = sessions.ViewerSessionStore(self.auth, {ALLOWED}, user_not_allowed, ttl=0.05)
        cookie, lease = await self.issue()
        task = await self.tracking_task(lease)
        await self.assert_cancelled(task)
        await self.assert_denied(self.store.authorize(cookie, request()))


class SameOriginPolicy(unittest.TestCase):
    def test_valid_same_origin_and_ajax_bootstrap_are_accepted(self):
        incoming = request(headers=CIMultiDict({
            "Origin": "https://ha.synthetic.invalid:8123", "Sec-Fetch-Site": "same-origin",
        }))
        sessions.check_same_origin(incoming, require_ajax=True)
        incoming = request(headers=CIMultiDict({"X-Requested-With": "XMLHttpRequest"}))
        sessions.check_same_origin(incoming, require_ajax=True)

    def test_cross_origin_null_duplicate_and_non_ajax_bootstrap_are_denied(self):
        values = [
            {}, {"Origin": "https://different.invalid"}, {"Origin": "null"},
            {"Sec-Fetch-Site": "same-site", "X-Requested-With": "XMLHttpRequest"},
            {"Sec-Fetch-Site": "cross-site", "X-Requested-With": "XMLHttpRequest"},
            {"Referer": "https://different.invalid/somewhere", "X-Requested-With": "XMLHttpRequest"},
            [("Origin", "https://ha.synthetic.invalid:8123"), ("Origin", "https://different.invalid")],
            [("Sec-Fetch-Site", "same-origin"), ("Sec-Fetch-Site", "cross-site")],
        ]
        for headers in values:
            with self.assertRaises(sessions.SessionDenied, msg=str(headers)):
                sessions.check_same_origin(request(headers=CIMultiDict(headers)), require_ajax=True)


if __name__ == "__main__":
    unittest.main()
