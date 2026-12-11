# Testing and compatibility

## Reproduce the checks

From the repository root:

```sh
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
python tools/validate_package.py --release
python tools/build_release.py
```

The independent suite tests the real aiohttp proxy against a synthetic Blue Iris server. Lease tests use HA-compatible synthetic users and refresh sessions. HTTP adapter tests substitute only HomeAssistantView and its request-key constants; they exercise the production handlers but do not claim to start Home Assistant or verify its bearer middleware.

For the real Chromium regression (also run by GitHub Actions):

```sh
npm install --no-save --package-lock=false playwright@1.56.1
npx playwright install --with-deps chromium
node tests/browser_sandbox.cjs
```

Set `PYTHON` or `CHROMIUM` to use an existing Python interpreter or Chromium executable. The browser fixture listens only on loopback and uses invented credentials and footage. It loads the production panel and proxy, serves hostile upstream script and headers, and checks both iframe and direct-document isolation. No production Home Assistant account is required.

## Release 0.1.3 checks

Executed on 11 December 2026 for 0.1.3: Python 3.14.10 with aiohttp 3.14.5, multidict 7.2.1 and yarl 1.25.1 passed all 41 Python tests; package validation passed, and the Chromium 156.0.8078.47 sandbox regression passed. The suite covers:

- HA-bound leases, independent users/sessions, current allowlist and local-only restrictions, renewal, expiry, logout/revocation and cancellation of active streams.
- Opaque frame capability authorization without cookies; missing, malformed, foreign-origin and revoked capability denial before upstream access; bootstrap retains strict same-origin enforcement.
- CORS preflight for JSON/media requests from Origin:null, without credentialed CORS or cookie fallback.
- Server CSP sandbox and iframe sandbox without allow-same-origin; direct document URLs retain isolation; hostile upstream policy cannot relax it.
- Real-browser denial of parent DOM, parent local storage and native cookie access, while JSON requests and image decoding succeed.
- Read-only command/path/query validation, fixed upstream host, encoded traversal denial, private credential/header filtering, upstream session replacement and renewal, redirects and streaming.
- Packaging, documentation presence, syntax and accidental-secret hygiene checks.

## Compatibility baseline and limits

The minimum supported Home Assistant version is 2026.11.3. Before 0.1.3, an isolated Home Assistant Core acceptance run verified authenticated owner and selected non-admin bootstrap, exclusion, real refresh-token revocation, integration reload/uninstall, and options/reconfiguration. Chromium playback acceptance used Blue Iris 6.1.4.13 / UI3 345 and verified advancing recorded and live video. Those historical results predate the opaque-origin change; they are not evidence that every browser, newer UI3 release or deployment works.

The 0.1.3 reproducible browser test focuses on the changed browser isolation and capability transport. UI3 preferences now remain in memory and reset on frame reload. The frame has no service worker, persistent storage, popup, download or top-navigation permission. A future UI3 version may require a compatibility adjustment; do not restore allow-same-origin to resolve it.

Remote-access reverse proxies, mobile companion apps and every media codec are not covered by the synthetic browser test. Report the HA, Blue Iris, UI3 and browser versions with a redacted failure. Never include capability URLs, viewer cookies, passwords, HA tokens or private recordings.
