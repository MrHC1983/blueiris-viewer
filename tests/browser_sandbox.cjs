/* Optional: pip install requirements-dev.txt; npm install playwright;
 * python dependencies must be available as PYTHON or python3.
 * Run: node tests/browser_sandbox.cjs
 */
const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const { chromium } = require('playwright');
(async () => {
  const server = spawn(process.env.PYTHON || 'python3', ['tests/browser_fixture.py']);
  let errors = ''; server.stderr.on('data', b => { errors += b; });
  let browser;
  try {
    const port = await new Promise((resolve, reject) => {
      server.stdout.once('data', b => resolve(Number(b.toString().trim())));
      server.once('exit', () => reject(new Error(errors)));
    });
    browser = await chromium.launch({executablePath:process.env.CHROMIUM || undefined,headless:true,args:['--no-sandbox']});
    const page = await browser.newPage();
    await page.goto(`http://127.0.0.1:${port}/`);
    await page.waitForFunction(() => document.querySelector('blueiris-viewer-panel')?.shadowRoot.querySelector('iframe').src.includes('/proxy/'));
    const frame = page.frames().find(f => f !== page.mainFrame());
    await frame.waitForFunction(() => window.probe?.done);
    const probe = await frame.evaluate(() => window.probe);
    assert.equal(probe.origin, 'null');
    assert.equal(probe.parentStorage.blocked, true);
    assert.equal(probe.parentDOM.blocked, true);
    assert.equal(probe.nativeCookie.blocked, true);
    assert.equal(probe.ownStorage, null);
    assert.equal(probe.cookie, '');
    assert.equal(probe.frameElement, null);
    assert.equal(probe.json, true);
    assert.equal(probe.image, 1);
    const url = frame.url();
    const attr = await page.locator('blueiris-viewer-panel').locator('iframe').getAttribute('sandbox');
    assert.equal(attr,'allow-scripts');
    const direct = await browser.newPage();
    const response = await direct.goto(url);
    assert.equal(response.headers()['content-security-policy'].split(';')[0], 'sandbox allow-scripts');
    assert.equal(response.headers()['access-control-allow-origin'], 'null');
    assert.equal(response.headers()['access-control-allow-credentials'], undefined);
    assert.equal(response.headers()['set-cookie'], undefined);
    await direct.waitForFunction(() => window.probe?.done);
    assert.equal(await direct.evaluate(() => self.origin),'null');
    assert.equal(await direct.evaluate(() => window.probe.ownStorage),null);
    assert.equal(await page.evaluate(() => localStorage.getItem('ha-token')),'synthetic-parent-secret');
    console.log('PASS: opaque iframe and direct-document CSP; parent storage/DOM/cookies blocked; credential-free JSON preflight and image decode; parent token unchanged.');
  } finally {
    if(browser)await browser.close();
    server.kill('SIGTERM');
  }
})().catch(e=>{console.error(e);process.exitCode=1;});
