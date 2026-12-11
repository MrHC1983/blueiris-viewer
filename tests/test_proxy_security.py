"""Request-level checks against a synthetic local Blue Iris server.

These tests exercise the real proxy transport, rather than a mocked HTTP client.
The tiny HTTP adapter supplies an already-authenticated synthetic identity; HA's
authentication boundary is tested separately. Every identifier and credential
here is an invented test fixture.
"""

import asyncio
import hashlib
import json
import re
import unittest

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from multidict import CIMultiDict
from yarl import URL

from _loader import load_module

proxy = load_module("proxy")

OWNER = "00000000000000000000000000000001"
VIEWER = "00000000000000000000000000000002"
EXCLUDED = "00000000000000000000000000000003"
PREFIX = "/api/blueiris_viewer/synthetic-entry/proxy"
USERNAME = "synthetic-viewer"
PASSWORD = "synthetic-test-password-only"


class ProxyConfiguration(unittest.TestCase):
    def test_origin_configuration_excludes_credentials_and_ambient_query(self):
        for value in [
            "ftp://camera.invalid", "file:///etc/passwd", "http://",
            "http://user:password@camera.invalid", "https://camera.invalid/?token=secret",
            "https://camera.invalid/#fragment", "https://camera.invalid/%252e%252e/escape",
            "https://camera.invalid/base\\escape",
        ]:
            with self.assertRaises(ValueError, msg=value):
                proxy.normalize_url(value)
        self.assertEqual(proxy.normalize_url("http://camera.invalid:8100/"), "http://camera.invalid:8100")

    def test_dedicated_account_requires_clips_and_rejects_control_permissions(self):
        good = {"admin": False, "clips": True, "audio": False, "ptz": False,
                "clipcreate": False, "changeprofile": False, "ptzpresetset": False}
        proxy.validate_permissions(good)
        for flag in ["admin", "audio", "ptz", "clipcreate", "changeprofile", "ptzpresetset"]:
            with self.assertRaises(proxy.ReadOnlyRequired, msg=flag):
                proxy.validate_permissions(good | {flag: True})
        for bad in [{}, good | {"clips": False}, good | {"admin": "false"}]:
            with self.assertRaises(proxy.ReadOnlyRequired):
                proxy.validate_permissions(bad)


class ProxySecurity(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.requests = []
        self.release = asyncio.Event()
        self.challenges = 0
        self.valid_sessions = set()
        self.admin = False
        self.override = None
        self.force_login_html = False
        self.base_path = ""

        async def fake_upstream(request):
            path = request.path.removeprefix(self.base_path)
            payload = await request.json() if path == "/json" else None
            self.requests.append({
                "headers": dict(request.headers), "path": request.path,
                "query": dict(request.query), "payload": payload,
            })
            if payload and payload["cmd"] == "login":
                if "session" not in payload:
                    self.challenges += 1
                    token = f"{self.challenges:032x}"
                    return web.json_response({"result": "fail", "session": token,
                                              "data": {"reason": "missing response"}})
                token = payload["session"]
                expected = hashlib.md5(
                    f"{USERNAME}:{token}:{PASSWORD}".encode(), usedforsecurity=False,
                ).hexdigest()
                if payload.get("response") != expected:
                    return web.json_response({"result": "fail", "data": {"reason": "bad credentials"}})
                self.valid_sessions.add(token)
                return web.json_response({
                    "result": "success", "session": token,
                    "data": {"admin": self.admin, "user": USERNAME, "clips": True,
                             "audio": False, "ptz": False, "clipcreate": False,
                             "changeprofile": False},
                })
            token = request.cookies.get("session")
            if payload:
                if payload.get("session") != token or token not in self.valid_sessions:
                    return web.json_response({"result": "fail", "data": {"reason": "Invalid session"}})
                return web.json_response({"result": "success", "session": token,
                                          "data": {"fixture": "read-only"}})
            if token not in self.valid_sessions:
                if path == "/ui3.htm":
                    return self.login_html()
                raise web.HTTPFound(location="/login.htm?page=%2Fui3.htm")
            if path == "/ui3.htm":
                if self.force_login_html:
                    return self.login_html()
                body = (
                    f'var appPath_raw = "{self.base_path}/";\r\n'
                    f'var local_bi_session = "{token}";\r\n'
                    'var override_js_time = "none";\r\n'
                    '<p>UI3 upstream copyright and license notice fixture</p>'
                    f'<link href="{self.base_path}/ui3/test.css">'
                ).encode()
                return web.Response(body=body, content_type="text/html", headers={
                    "Set-Cookie": f"session={token}; Path=/; SameSite=None",
                })
            if path == "/ui3/ui3-local-overrides.js":
                if self.override is None:
                    return web.Response(status=404)
                return web.Response(body=self.override)
            if path == "/image/front":
                return web.Response(body=b"jpeg-fixture", content_type="image/jpeg")
            if path == "/ui3/redirect-external.js":
                raise web.HTTPFound(location="https://unrelated-upstream.invalid/secret")
            if path == "/ui3/redirect-local.js":
                raise web.HTTPFound(location=self.base_path + "/ui3/test.css")
            if path == "/ui3/redirect-absolute.js":
                raise web.HTTPFound(location=str(self.upstream.make_url(self.base_path + "/ui3/test.css")))
            if path == "/ui3/redirect-backslash.js":
                return web.Response(status=302, headers={"Location": "\\\\unrelated-upstream.invalid/"})
            if path == "/ui3/redirect-traversal.js":
                return web.Response(status=302, headers={"Location": "../../outside-viewer"})
            if path.startswith(("/file/clips/", "/video/")):
                response = web.StreamResponse(status=206, headers={
                    "Content-Range": "bytes 0-5/6", "X-Frame-Options": "SAMEORIGIN",
                })
                await response.prepare(request)
                await response.write(b"abc")
                await self.release.wait()
                await response.write(b"def")
                await response.write_eof()
                return response
            return web.Response(text="synthetic-static-asset")

        upstream = web.Application()
        upstream.router.add_route("*", "/{path:.*}", fake_upstream)
        self.upstream = TestServer(upstream)
        await self.upstream.start_server()

        from aiohttp import ClientSession, DummyCookieJar

        self.http = ClientSession(cookie_jar=DummyCookieJar())
        self.viewer = proxy.BlueIrisProxy(
            self.http, str(self.upstream.make_url("/")).rstrip("/"),
            USERNAME, PASSWORD, [OWNER, VIEWER],
        )

        async def adapter(request):
            # Test harness only. Production obtains this identity from its
            # validated HA-bound viewer lease, never a client identity header.
            user_id = request.headers.get("X-Test-Authenticated-User")
            if user_id not in {OWNER, VIEWER}:
                raise web.HTTPForbidden()
            return await self.viewer.handle(
                request, prefix=PREFIX, raw_path=request.raw_path[len(PREFIX):],
                user_id=user_id, secure=request.secure,
            )

        app = web.Application()
        app.router.add_route("*", PREFIX + "/{path:.*}", adapter)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()

    async def asyncTearDown(self):
        self.release.set()
        await self.client.close()
        await self.http.close()
        await self.upstream.close()

    @staticmethod
    def login_html():
        return web.Response(
            body=b'<title>Blue Iris Login</title>\r\nvar existingSession = "synthetic-server-challenge";\r\nvar authStatus = "0";\r\n',
            content_type="text/html",
        )

    @staticmethod
    def headers(user=OWNER):
        return {"X-Test-Authenticated-User": user}

    async def get(self, path, user=OWNER, **kwargs):
        return await self.client.get(PREFIX + path, headers=self.headers(user) | kwargs.pop("headers", {}), **kwargs)

    async def post(self, payload, user=OWNER, path="/json", **kwargs):
        return await self.client.post(PREFIX + path, json=payload, headers=self.headers(user) | kwargs.pop("headers", {}), **kwargs)

    async def bootstrap(self, user=OWNER):
        response = await self.get("/ui3.htm", user)
        self.assertEqual(response.status, 200)
        body = await response.text()
        public = re.search(r'var local_bi_session = "([a-f0-9]+)";', body)[1]
        return response, body, public

    async def test_all_response_types_have_opaque_csp_and_no_browser_cookies(self):
        for path in ["/ui3.htm", "/image/front", "/ui3/test.css", "/ui3/ui3-local-overrides.js"]:
            response = await self.get(path)
            await response.read()
            self.assertEqual(response.headers["Content-Security-Policy"].split(";")[0], "sandbox allow-scripts")
            self.assertEqual(response.headers["Access-Control-Allow-Origin"], "null")
            self.assertNotIn("Set-Cookie", response.headers)
            self.assertNotIn("Access-Control-Allow-Credentials", response.headers)
            self.assertEqual(response.headers["Referrer-Policy"], "no-referrer")
        response = await self.post({"cmd": "login"})
        self.assertEqual(response.headers["Content-Security-Policy"].split(";")[0], "sandbox allow-scripts")
        self.assertNotIn("Set-Cookie", response.headers)

    async def test_unknown_identity_never_contacts_upstream(self):
        for headers in [{}, self.headers(EXCLUDED), {"X-Remote-User-Id": OWNER}]:
            response = await self.client.get(PREFIX + "/ui3.htm", headers=headers)
            self.assertEqual(response.status, 403)
        self.assertEqual(self.requests, [])

    async def test_mutations_are_blocked_before_upstream_authentication(self):
        for path in [
            "/admin?camera=front&trigger", "/audio/front/temp.wav", "/ptz/front",
            "/file/clips/sample?record=1", "/file/clips/sample?dl=1",
            "/time/set?profile=7", "/ui3.htm?user=admin&pw=private",
        ]:
            response = await self.get(path)
            self.assertEqual(response.status, 403, path)
        for payload in [
            {"cmd": "ptz"}, {"cmd": "camconfig", "camera": "front"},
            {"cmd": "status", "profile": 2}, {"cmd": "status", "admin": "reboot"},
            {"cmd": "alertlist", "delete": True}, {"cmd": "cliplist", "reset": True},
            {"cmd": "update"}, {"cmd": "export"}, {"cmd": "delclip"}, {"cmd": "trigger"},
            {"cmd": "users"}, {"cmd": "userconfig"},
        ]:
            response = await self.post(payload)
            self.assertEqual(response.status, 403, payload)
        response = await self.client.post(PREFIX + "/audio/front", data=b"talk-data", headers=self.headers())
        self.assertIn(response.status, {403, 405})
        response = await self.get("/video/front/2.0", headers={"Upgrade": "websocket"})
        self.assertEqual(response.status, 403)
        self.assertEqual(self.requests, [])

    async def test_bootstrap_uses_dedicated_account_without_browser_secrets(self):
        response, body, public = await self.bootstrap()
        self.assertEqual(self.challenges, 1)
        state = self.viewer.auth.users[OWNER]
        self.assertNotEqual(public, state.token)
        outward = body + str(response.headers)
        self.assertNotIn(PASSWORD, outward)
        self.assertNotIn(state.token, outward)
        self.assertIn('var appPath_raw = "' + PREFIX + '/";', body)
        self.assertIn("UI3 upstream copyright and license notice fixture", body)
        metadata = await self.post({
            "cmd": "login", "session": "different-synthetic-admin-session",
            "response": "different-synthetic-admin-digest", "uuid": "browser-device", "devicetype": "UI3",
        }, path="/json?login")
        value = await metadata.json()
        self.assertEqual(value["session"], public)
        self.assertFalse(value["data"]["admin"])
        self.assertEqual(value["data"]["user"], USERNAME)
        self.assertEqual(len(self.requests), 3)
        self.assertNotIn("different-synthetic-admin", json.dumps(self.requests))
        self.assertNotIn(PASSWORD, json.dumps(self.requests))

    async def test_distinct_ha_users_have_separate_upstream_sessions(self):
        _, _, first = await self.bootstrap(OWNER)
        _, _, second = await self.bootstrap(VIEWER)
        self.assertNotEqual(first, second)
        self.assertNotEqual(self.viewer.auth.users[OWNER].token, self.viewer.auth.users[VIEWER].token)

    async def test_expired_json_session_is_renewed_once_under_concurrency(self):
        _, _, public = await self.bootstrap()
        previous_token = self.viewer.auth.users[OWNER].token
        self.valid_sessions.clear()
        responses = await asyncio.gather(*[
            self.post({"cmd": "status", "session": public}, path="/json?status")
            for _ in range(4)
        ])
        for response in responses:
            self.assertEqual(response.status, 200)
            value = await response.json()
            self.assertEqual(value["result"], "success")
            self.assertEqual(value["session"], public)
        self.assertEqual(self.challenges, 2)
        self.assertNotEqual(previous_token, self.viewer.auth.users[OWNER].token)

    async def test_expired_media_redirect_renews_without_serving_login_page(self):
        await self.bootstrap()
        self.valid_sessions.clear()
        response = await self.get("/image/front?session=stale-synthetic-browser-token")
        self.assertEqual(response.status, 200)
        self.assertEqual(await response.read(), b"jpeg-fixture")
        self.assertEqual(self.challenges, 2)
        self.assertEqual(self.requests[-1]["query"]["session"], self.viewer.auth.users[OWNER].token)

    async def test_http_200_login_html_is_renewed_and_never_exposed(self):
        _, _, public = await self.bootstrap()
        self.valid_sessions.clear()
        response, body, renewed_public = await self.bootstrap()
        self.assertEqual(public, renewed_public)
        self.assertEqual(self.challenges, 2)
        self.assertNotIn("existingSession", body)
        self.assertNotIn("synthetic-server-challenge", body + str(response.headers))
        self.force_login_html = True
        response = await self.get("/ui3.htm")
        self.assertEqual(response.status, 503)
        self.assertNotIn("synthetic-server-challenge", await response.text() + str(response.headers))
        self.assertEqual(self.challenges, 3)

    async def test_media_is_incremental_and_ha_secrets_do_not_reach_blue_iris(self):
        response = await self.get("/file/clips/sample?session=browser-admin-token&audio=1", headers={
            "Authorization": "Bearer synthetic-ha-access-token",
            "Cookie": "viewer=synthetic-ha-cookie; session=synthetic-admin-bi-token",
            "X-Real-IP": "198.51.100.8", "Forwarded": "for=198.51.100.8",
            "X-Forwarded-For": "198.51.100.8", "X-Remote-User-Id": EXCLUDED,
            "X-HA-Access": "synthetic-legacy-ha-secret", "X-Supervisor-Token": "synthetic-supervisor-token",
            "Range": "bytes=0-5",
        })
        self.assertEqual(response.status, 206)
        self.assertEqual(await asyncio.wait_for(response.content.readexactly(3), 1), b"abc")
        self.release.set()
        self.assertEqual(await response.read(), b"def")
        forwarded = CIMultiDict(self.requests[-1]["headers"])
        for header in ["Authorization", "X-Real-IP", "Forwarded", "X-Forwarded-For", "X-Remote-User-Id", "X-HA-Access", "X-Supervisor-Token"]:
            self.assertNotIn(header, forwarded)
        state = self.viewer.auth.users[OWNER]
        self.assertEqual(forwarded["Cookie"], "session=" + state.token)
        self.assertEqual(self.requests[-1]["query"]["session"], state.token)
        self.assertEqual(self.requests[-1]["query"]["audio"], "0")
        self.assertEqual(forwarded["Range"], "bytes=0-5")
        self.assertEqual(response.headers["Content-Range"], "bytes 0-5/6")

    async def test_local_overrides_are_preserved_and_old_admin_autologin_cleared(self):
        response = await self.get("/ui3/ui3-local-overrides.js")
        self.assertEqual(response.status, 200)
        body = await response.read()
        self.assertIn(b"ui3_openARecording", body)
        self.assertIn(b"bi_password", body)
        self.override = b"window.syntheticExistingCustomization = true;"
        response = await self.get("/ui3/ui3-local-overrides.js")
        body = await response.read()
        self.assertIn(self.override, body)
        self.assertIn(b"ui3_openARecording", body)

    async def test_camlist_counter_reset_is_removed(self):
        response = await self.post({"cmd": "camlist", "session": "public-placeholder", "reset": 2})
        self.assertEqual(response.status, 200)
        self.assertNotIn("reset", self.requests[-1]["payload"])

    async def test_administrator_account_is_refused(self):
        self.admin = True
        response = await self.get("/ui3.htm")
        self.assertEqual(response.status, 503)
        self.assertFalse(any(item["path"] == "/ui3.htm" for item in self.requests))
        self.assertNotIn(PASSWORD, await response.text())

    async def test_external_redirect_cannot_choose_a_new_target(self):
        response = await self.get("/ui3/redirect-external.js", allow_redirects=False)
        self.assertEqual(response.status, 502)
        self.assertNotIn("Location", response.headers)
        response = await self.get("/ui3/redirect-local.js", allow_redirects=False)
        self.assertIn(response.status, {301, 302, 303, 307, 308})
        self.assertEqual(response.headers["Location"], PREFIX + "/ui3/test.css")

    async def test_encoded_path_escape_is_rejected_before_upstream(self):
        for raw in ["/%2e%2e/admin", "/%252e%252e/admin", "/%25252e%25252e/admin", "//unrelated.invalid/", "/%2funrelated.invalid/"]:
            response = await self.client.get(URL(PREFIX + raw, encoded=True), headers=self.headers())
            self.assertIn(response.status, {400, 403}, raw)
        self.assertEqual(self.requests, [])

    async def test_browser_normalized_redirects_cannot_escape_the_proxy(self):
        for path in ["/ui3/redirect-backslash.js", "/ui3/redirect-traversal.js"]:
            response = await self.get(path, allow_redirects=False)
            self.assertEqual(response.status, 502, path)
            self.assertNotIn("Location", response.headers)

    async def test_configured_upstream_base_path_is_applied_exactly_once(self):
        self.base_path = "/blueiris"
        self.viewer = proxy.BlueIrisProxy(
            self.http, str(self.upstream.make_url(self.base_path)), USERNAME, PASSWORD, [OWNER, VIEWER],
        )
        _, body, _ = await self.bootstrap()
        self.assertIn('var appPath_raw = "' + PREFIX + '/";', body)
        self.assertIn('href="' + PREFIX + '/ui3/test.css"', body)
        self.assertNotIn(PREFIX + "/blueiris/", body)
        self.assertEqual([item["path"] for item in self.requests], [
            "/blueiris/json", "/blueiris/json", "/blueiris/ui3.htm",
        ])
        for path in ["/ui3/redirect-local.js", "/ui3/redirect-absolute.js"]:
            response = await self.get(path, allow_redirects=False)
            self.assertEqual(response.status, 302)
            self.assertEqual(response.headers["Location"], PREFIX + "/ui3/test.css")
        response = await self.get("/ui3/test.css")
        self.assertEqual(response.status, 200)
        self.assertEqual(self.requests[-1]["path"], "/blueiris/ui3/test.css")


if __name__ == "__main__":
    unittest.main()
