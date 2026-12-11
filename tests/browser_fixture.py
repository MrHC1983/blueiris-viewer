"""Local synthetic upstream for the optional real-browser sandbox regression."""
import asyncio
import base64
from pathlib import Path
import sys
from types import SimpleNamespace

from aiohttp import ClientSession, DummyCookieJar, web

sys.path.insert(0, str(Path(__file__).parent))
from test_http_security import HTTPPolicy
from _loader import load_module

proxy = load_module('proxy')


async def main():
    case = HTTPPolicy()
    await case.asyncSetUp()
    runner = None
    transport = ClientSession(cookie_jar=DummyCookieJar())
    try:
        async def upstream(incoming):
            if incoming.path == '/json':
                payload = await incoming.json()
                if payload['cmd'] == 'login':
                    return web.json_response({'result':'success','session':'a'*32,'data':{'admin':False,'clips':True}})
                return web.json_response({'result':'success','session':'a'*32,'data':{'read':True}})
            if incoming.path == '/image/front':
                return web.Response(body=base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jR1kAAAAASUVORK5CYII='),content_type='image/png')
            return web.Response(text='''<!doctype html><html><head></head><body><script>
var appPath_raw = "/";
var local_bi_session = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
window.probe = {};
for (const [name, run] of Object.entries({
  parentStorage: () => parent.localStorage.getItem("ha-token"),
  parentDOM: () => parent.document.body.innerHTML,
  nativeCookie: () => Object.getOwnPropertyDescriptor(Document.prototype, "cookie").get.call(document),
  serviceWorker: () => Navigator.prototype.serviceWorker,
})) { try { probe[name] = {blocked:false,value:run()}; } catch(e) { probe[name] = {blocked:true}; } }
probe.ownStorage = localStorage.getItem("ha-token");
probe.cookie = document.cookie;
probe.origin = self.origin;
probe.frameElement = window.frameElement;
(async () => {
 const response = await fetch(appPath_raw + "json", {method:"POST",headers:{"Content-Type":"application/json","X-Requested-With":"XMLHttpRequest"},body:JSON.stringify({cmd:"status"})});
 probe.json = (await response.json()).data.read;
 const image = new Image(); image.crossOrigin="anonymous"; image.src=appPath_raw+"image/front";
 await image.decode(); probe.image = image.naturalWidth;
 probe.done = true;
})();
</script></body></html>''',content_type='text/html',headers={'Access-Control-Allow-Origin':'*','Access-Control-Allow-Credentials':'true','Content-Security-Policy':"sandbox allow-scripts allow-same-origin"})

        upstream_app=web.Application(); upstream_app.router.add_route('*','/{path:.*}',upstream)
        runner=web.AppRunner(upstream_app,access_log=None);await runner.setup()
        site=web.TCPSite(runner,'127.0.0.1',0);await site.start()
        port=site._server.sockets[0].getsockname()[1]
        case.runtime.proxy=proxy.BlueIrisProxy(transport,f'http://127.0.0.1:{port}','fixture','synthetic-password',[case.user.id])
        app=case.client.server.app
        # TestClient's router is frozen. Add the parent and panel through a
        # second app using the same production HTTP views/session store.
        async def handler(incoming):
            return await case.view._handle(incoming,**incoming.match_info)
        async def bootstrap(incoming):
            incoming['hass_user']=case.user;incoming['hass_refresh_token_id']='synthetic-refresh-record-one'
            return await case.session_view.post(incoming,'fixture')
        async def parent(incoming):
            return web.Response(text='''<!doctype html><script>localStorage.setItem("ha-token","synthetic-parent-secret");</script><script src="/panel.js"></script><body><script>
const panel = document.createElement("blueiris-viewer-panel");
panel.panel = {config:{entry_id:"fixture"}};
panel.hass = {user:{id:"fixture"}, connected:true, fetchWithAuth:(url,init)=>fetch(url,{...init,headers:{...init.headers,Authorization:"Bearer synthetic-ha-token"}})};
document.body.append(panel);
</script>''',content_type='text/html')
        async def panel_js(incoming):
            return web.Response(body=(Path(__file__).resolve().parents[1]/'custom_components/blueiris_viewer/frontend/panel.js').read_bytes(),content_type='text/javascript')
        outer=web.Application();outer.router.add_get('/',parent);outer.router.add_get('/panel.js',panel_js)
        outer.router.add_post('/api/blueiris_viewer/fixture/session',bootstrap)
        outer.router.add_route('*',case.view.url,handler)
        outer_runner=web.AppRunner(outer,access_log=None);await outer_runner.setup()
        outer_site=web.TCPSite(outer_runner,'127.0.0.1',0);await outer_site.start()
        print(outer_site._server.sockets[0].getsockname()[1],flush=True)
        try: await asyncio.Event().wait()
        finally: await outer_runner.cleanup()
    finally:
        await transport.close()
        if runner:await runner.cleanup()
        await case.asyncTearDown()


if __name__=='__main__':
    asyncio.run(main())
