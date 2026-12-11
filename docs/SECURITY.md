# Security design

## Access boundary

Only an authenticated Home Assistant user selected in the integration's allowlist can bootstrap the viewer. Bootstrap is an authenticated POST, not a URL containing an access token. It creates an opaque HttpOnly cookie scoped to this integration entry's API path.

The server binds each cookie to its Home Assistant user and refresh token. It checks the current user, allowlist, refresh-session validity and Home Assistant authentication restrictions on subsequent requests. Client-supplied identity headers do not grant access. Revocation callbacks, expiry handling and integration unloading invalidate sessions and cancel active work.

The renewal cookie remains HttpOnly and SameSite=Strict, with Secure on HTTPS. It is used only by the Home Assistant panel's authenticated bootstrap/renewal request. The opaque viewer does not need cross-site cookies or any HA token.

Bootstrap returns a separate 256-bit read-only capability, derived using HMAC-SHA256 with a process-random secret. The frame URL and rewritten asset/media URLs carry this capability. Only its hash and lease mapping are retained; the renewal cookie is not disclosed to UI3. The capability is checked against the same HA user/refresh-session binding on every request, expires with the five-minute lease, and is invalidated on revocation, unload or restart. Renewal does not reload playback. Capabilities cannot bootstrap or renew a session or grant general HA API access.

Treat capability URLs as private credentials for the restricted viewer. Do not share/bookmark them or include them in access logs, diagnostics or screenshots. Responses use no-store and no-referrer. Use HTTPS over untrusted networks. The integration does not protect an already-compromised Home Assistant frontend or host.

## Upstream credentials

The dedicated Blue Iris username and password are stored in a Home Assistant configuration entry. They are not sent to the panel or stored in browser local storage. Blue Iris challenge-response login happens on the Home Assistant server. Upstream session identifiers are replaced with viewer compatibility values in responses and requests.

Configuration files, backups, process memory and an administrator of the Home Assistant host can access these credentials. This integration does not claim to encrypt secrets independently of Home Assistant. Use a unique account and password for this integration.

## Read-only policy

The proxy validates the operation before opening an upstream request. It permits a small list of JSON commands and fields for status, cameras, clips, alerts and playback timeline operations. Unknown commands, extra fields, administrative paths, upgrades and control operations are refused. The optional camera-list alert-counter reset is stripped. Audio is forced off.

The Blue Iris account must independently be configured for viewing only. Setup rejects known administrative, profile-change, PTZ, audio and clip-creation permissions, and requires clip viewing. Per-camera and version-specific native settings must still be reviewed in Blue Iris.

This is defence in depth: native account restrictions reduce the consequence of a proxy bug, while the proxy's request policy prevents unsupported operations through this viewer.

## Network target and content

Only the configured Blue Iris HTTP/HTTPS origin and base path are used. Client input cannot choose an upstream host. Credentials, fragments and query strings are not permitted in the configured base URL. Redirects are not followed to arbitrary targets. Encoded path traversal and unexpected media query parameters are rejected.

An administrator who configures a server URL can direct Home Assistant to that server. This integration is not an SSRF boundary against a trusted Home Assistant administrator.

UI3 is displayed in an iframe with `sandbox="allow-scripts"`; `allow-same-origin` is deliberately absent. Every proxied response also receives `Content-Security-Policy: sandbox allow-scripts`, with object/frame/worker loading, form submission and base-URL changes disabled. Opening a proxy document directly therefore retains the opaque origin. UI3 cannot read the parent DOM, Home Assistant local storage or real document cookies, remove its sandbox, navigate the top-level page, or install a service worker.

A small integration-owned shim supplies in-memory UI3 preferences and a compatibility cookie; it never bridges parent data or messages. Preferences reset when the frame reloads. Native browser storage and cookies remain inaccessible to the opaque document.

The capability route permits `Origin: null` and cross-site fetch metadata because browsers use these for opaque frames. `null` alone grants no access: authorization always requires a valid capability. CORS is limited to this route and the literal null origin, never allows credentials, and permits only GET/HEAD/POST and the Content-Type, Range and X-Requested-With preflight headers. Missing, expired and revoked capabilities are refused before any upstream call, including preflight. Bootstrap retains the strict same-origin policy and HA bearer authentication. The old cookie-only proxy URLs no longer exist.

Upstream cookies and CORS/CSP/reporting headers cannot replace the integration's isolation policy. A compromised Blue Iris server can still expose or falsify the footage available to its dedicated account and knows its own content; keep that server maintained.

## What is intentionally excluded

- No Blue Iris administrator credentials are accepted for the viewer.
- No shared login link containing a password or bearer token is generated.
- No unrestricted HTTP proxy, Blue Iris JSON tunnel or WebSocket tunnel is provided.
- No camera control, triggering, clip deletion, export, server settings or audio talk/listen is exposed.
- No telemetry, cloud relay or automatic upload of footage is included.

## Reporting a problem

For a suspected vulnerability, use the repository's private security-reporting feature when available. Include versions, a minimal reproduction and the expected access rule. Exclude credentials, tokens and personal footage. Do not publish an exploitable issue containing live private access details.

The independent tests and executed acceptance results are documented in [TESTING.md](TESTING.md). Passing them is useful evidence for the behaviours tested, not a claim that every deployment or future Blue Iris release is covered.
