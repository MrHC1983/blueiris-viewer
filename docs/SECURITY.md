# Security design

## Access boundary

Only an authenticated Home Assistant user selected in the integration's allowlist can bootstrap the viewer. Bootstrap is an authenticated POST, not a URL containing an access token. It creates an opaque HttpOnly cookie scoped to this integration entry's API path.

The server binds each cookie to its Home Assistant user and refresh token. It checks the current user, allowlist, refresh-session validity and Home Assistant authentication restrictions on subsequent requests. Client-supplied identity headers do not grant access. Revocation callbacks, expiry handling and integration unloading invalidate sessions and cancel active work.

The viewer cookie is a bearer credential for this restricted viewer. HttpOnly prevents ordinary JavaScript from reading it, but cannot protect a browser or Home Assistant origin that is already compromised. HTTPS should protect access over untrusted networks. Cookies are marked Secure when the request is HTTPS.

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

UI3 HTML and JavaScript are served from the configured Blue Iris server through Home Assistant's origin. That server and its UI3 code must be trusted. A compromised UI3 response could execute in the Home Assistant origin; path-scoped cookies and proxy operation restrictions are **not** a JavaScript sandbox. Do not connect an untrusted server or serve arbitrary web content through this integration.

## What is intentionally excluded

- No Blue Iris administrator credentials are accepted for the viewer.
- No shared login link containing a password or bearer token is generated.
- No unrestricted HTTP proxy, Blue Iris JSON tunnel or WebSocket tunnel is provided.
- No camera control, triggering, clip deletion, export, server settings or audio talk/listen is exposed.
- No telemetry, cloud relay or automatic upload of footage is included.

## Reporting a problem

For a suspected vulnerability, use the repository's private security-reporting feature when available. Include versions, a minimal reproduction and the expected access rule. Exclude credentials, tokens and personal footage. Do not publish an exploitable issue containing live private access details.

The independent tests and executed acceptance results are documented in [TESTING.md](TESTING.md). Passing them is useful evidence for the behaviours tested, not a claim that every deployment or future Blue Iris release is covered.
