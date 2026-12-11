"""Exercise the production HTTP adapter with a synthetic HA binding.

HomeAssistantView is only a route base class here; this does not simulate or
claim to verify HA bearer authentication itself. The browser suite uses these
same production capability handlers rather than a permissive test proxy.
"""
import importlib.util
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch
import warnings

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from multidict import CIMultiDict

from _loader import load_module
from test_sessions_security import ALLOWED, REFRESH, FakeAuth, request, user_not_allowed

sessions = load_module('sessions')
proxy = load_module('proxy')


def load_http():
    # Load the actual adapter with only HA's route base/constants substituted.
    stub = ModuleType('homeassistant.components.http')
    stub.HomeAssistantView = object
    stub.KEY_HASS_USER = 'hass_user'
    stub.KEY_HASS_REFRESH_TOKEN_ID = 'hass_refresh_token_id'
    name = '_blueiris_viewer_test_target.http_policy'
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parents[1] / 'custom_components/blueiris_viewer/http.py')
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {'homeassistant': ModuleType('homeassistant'),
                                'homeassistant.components': ModuleType('homeassistant.components'),
                                'homeassistant.components.http': stub}):
        spec.loader.exec_module(module)
    return module


http = load_http()


class HTTPPolicy(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.auth = FakeAuth()
        self.user, _ = self.auth.add(ALLOWED, REFRESH)
        self.store = sessions.ViewerSessionStore(self.auth, {ALLOWED}, user_not_allowed)
        self.calls = []

        async def handle(incoming, **kwargs):
            self.calls.append(kwargs)
            if kwargs['raw_path'].startswith('/json'):
                return proxy.json_response({'result': 'success'}, SimpleNamespace(token='', public_token='fixture'), kwargs['prefix'], False)
            return web.Response(text='<script>window.fixture = true</script>', content_type='text/html', headers=proxy.isolated_headers())

        self.runtime = SimpleNamespace(sessions=self.store, prefix='/api/blueiris_viewer/fixture/proxy', proxy=SimpleNamespace(handle=handle))
        self.entries = {'fixture': self.runtime}
        self.session_view = http.ViewerSessionView(self.entries)
        self.view = http.ViewerProxyView(self.entries)
        self.cookie, self.lease = await self.store.issue(ALLOWED, REFRESH, request())
        self.capability = self.store.viewer_capability(self.cookie)
        self.prefix = self.runtime.prefix + '/' + self.capability
        app = web.Application()

        async def adapter(incoming):
            return await self.view._handle(incoming, **incoming.match_info)

        async def bootstrap(incoming):
            with warnings.catch_warnings():
                warnings.simplefilter('ignore', web.NotAppKeyWarning)
                incoming['hass_user'] = self.user
                incoming['hass_refresh_token_id'] = REFRESH
            return await self.session_view.post(incoming, 'fixture')

        app.router.add_route('*', self.view.url, adapter)
        app.router.add_post('/api/blueiris_viewer/fixture/session', bootstrap)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()

    async def asyncTearDown(self):
        self.store.close()
        await self.client.close()

    async def test_capability_without_cookie_allows_opaque_origin_json_and_media(self):
        response = await self.client.post(self.prefix + '/json', json={'cmd':'status'}, headers={'Origin':'null','Sec-Fetch-Site':'cross-site'})
        self.assertEqual(response.status, 200)
        self.assertEqual(response.headers['Access-Control-Allow-Origin'], 'null')
        self.assertNotIn('Set-Cookie', response.headers)
        self.assertNotIn('Access-Control-Allow-Credentials', response.headers)
        self.assertEqual(response.headers['Content-Security-Policy'].split(';')[0], 'sandbox allow-scripts')
        response = await self.client.get(self.prefix + '/image/front', headers={'Sec-Fetch-Site':'cross-site'})
        self.assertEqual(response.status, 200)
        self.assertEqual(self.calls[-1]['raw_path'], '/image/front')

    async def test_null_origin_cookie_or_ha_identity_cannot_replace_capability(self):
        bad = '0'*64
        for headers in ({'Origin':'null'}, {'Cookie':'blueiris_viewer='+self.cookie}, {'Authorization':'Bearer synthetic-ha-token'}):
            response = await self.client.get(self.runtime.prefix + '/' + bad + '/ui3.htm', headers=headers)
            self.assertEqual(response.status, 403)
        self.assertEqual(self.calls, [])
        response = await self.client.get(self.runtime.prefix + '/ui3.htm', headers={'Cookie':'blueiris_viewer='+self.cookie})
        self.assertEqual(response.status, 404)

    async def test_foreign_duplicate_origin_and_unexpected_preflight_are_denied(self):
        for headers in ({'Origin':'https://attacker.invalid'}, CIMultiDict([('Origin','null'),('Origin','null')]), {'Origin':'null','Sec-Fetch-Site':'same-site'}):
            response = await self.client.get(self.prefix + '/ui3.htm', headers=headers)
            self.assertEqual(response.status, 403)
        for method, fields, expected in [('POST','content-type, x-requested-with',204),('DELETE','content-type',403),('POST','authorization',403),('POST','cookie',403)]:
            response = await self.client.options(self.prefix + '/json', headers={'Origin':'null', 'Access-Control-Request-Method':method,'Access-Control-Request-Headers':fields})
            self.assertEqual(response.status, expected)
        self.assertEqual(self.calls, [])

    async def test_revoked_capability_and_preflight_are_denied(self):
        self.auth.revoke(REFRESH)
        for method in ('get','options'):
            response = await getattr(self.client, method)(self.prefix + '/ui3.htm', headers={'Origin':'null','Access-Control-Request-Method':'GET'})
            self.assertEqual(response.status,403)
        self.assertEqual(self.store.viewer_keys,{})
        self.assertEqual(self.calls,[])

    async def test_bootstrap_remains_same_origin_and_strict_cookie(self):
        url='/api/blueiris_viewer/fixture/session'
        response=await self.client.post(url,json={},headers={'Authorization':'Bearer synthetic-ha-token','Origin':'null','Sec-Fetch-Site':'cross-site'})
        self.assertEqual(response.status,403)
        response=await self.client.post(url,json={},headers={'Authorization':'Bearer synthetic-ha-token','Origin':str(self.client.make_url('/')).rstrip('/'),'Sec-Fetch-Site':'same-origin'})
        self.assertEqual(response.status,200)
        body=await response.json()
        self.assertNotIn(self.cookie,body['iframe_url'])
        self.assertIn('SameSite=Strict',response.headers['Set-Cookie'])
        self.assertIn('HttpOnly',response.headers['Set-Cookie'])
        self.assertNotIn('Access-Control-Allow-Origin',response.headers)

    async def test_renewal_keeps_capability_and_expiry_revokes_it(self):
        cookie, lease=await self.store.issue(ALLOWED,REFRESH,request(),old_cookie=self.cookie)
        self.assertIs(lease,self.lease)
        self.assertEqual(self.store.viewer_capability(cookie),self.capability)
        lease.expires_at=0
        with self.assertRaises(sessions.SessionDenied):
            await self.store.authorize_viewer(self.capability,request())
        self.assertEqual(self.store.viewer_keys,{})
