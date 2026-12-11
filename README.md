# Blue Iris Viewer for Home Assistant

Open live cameras and recent motion recordings from the Home Assistant sidebar, with automatic Blue Iris sign-in and access limited to the Home Assistant users you choose.

Blue Iris Viewer is a custom integration intended for installation through **HACS → Integrations**. It connects to your existing Blue Iris installation and displays that installation's UI3 interface. It does not require a Supervisor app or a second Blue Iris server.

## What you get

- **Live cameras and recordings:** choose a camera, browse alerts, and play retained footage. The viewer initially opens the alert list and requests its newest available recording.
- **Automatic sign-in:** use your normal Home Assistant login; the integration signs in to Blue Iris on the server.
- **Explicit access:** select the Home Assistant users who may open the viewer. Other users are refused even if they know its URL.
- **Read-only operation:** live video and recording playback are allowed. Camera control, profile changes, triggering, deletion, export and server administration are blocked.
- **A dedicated Blue Iris account:** setup checks that the account is non-administrative, permits recordings, and has no supported control, audio or clip-creation permissions.
- **Separate sessions:** each authenticated Home Assistant browser session receives separate viewer access. The Blue Iris password and upstream session identifiers are kept out of browser requests.

This integration provides the viewer panel. Camera entities, motion sensors and automations from another Blue Iris integration can continue to operate independently.

## Requirements

- Home Assistant **2026.11.3 or later**. See [tested compatibility](docs/TESTING.md) for the exact versions verified for this release.
- A working, licensed Blue Iris server with its web server and bundled UI3 enabled.
- Network access from the **Home Assistant server** to the Blue Iris web server.
- A dedicated Blue Iris user configured for viewing only.
- HACS for the HACS installation method; manual installation is also available.

The camera selector and recording history come from Blue Iris. Restrict cameras on the dedicated Blue Iris account if only some cameras should be visible. All permitted Home Assistant users share that account's camera permissions.

## Installation

Until the default catalogue submission is accepted, install it as a HACS custom repository:

1. Open **HACS → ⋮ → Custom repositories**.
2. Add `https://github.com/MrHC1983/blueiris-viewer` as an **Integration**.
3. Download **Blue Iris Viewer**, then restart Home Assistant.
4. Open **Settings → Devices & services → Add integration → Blue Iris Viewer**.
5. Enter the Blue Iris web-server URL and dedicated viewing account, then select the Home Assistant users who may use it.
6. Open **Blue Iris Viewer** in the Home Assistant sidebar.

For manual installation, copy `custom_components/blueiris_viewer` into your Home Assistant configuration's `custom_components` directory and restart. Do not copy the entire repository into that directory.

See [installation and account setup](docs/INSTALL.md) for the Blue Iris permission checklist and troubleshooting.

## How access works

Home Assistant authenticates the viewer's bootstrap request. The integration then issues a short-lived, path-scoped, HttpOnly viewer cookie tied to that Home Assistant user and refresh session. The panel also receives a separate, short-lived read-only capability for the sandboxed viewer. Every capability request checks the Home Assistant binding and current allowlist before contacting Blue Iris. The renewal cookie remains SameSite=Strict and is never used to authenticate the isolated frame. Revoked sessions and integration unloading terminate active viewer work.

The browser connects to Home Assistant for the page, images and streams. Home Assistant performs the Blue Iris challenge login and forwards permitted operations to the configured server. This avoids putting the Blue Iris password in a dashboard URL or asking household members to share a Blue Iris login.

Home Assistant stores the dedicated account credentials in its configuration entry. Protect your Home Assistant configuration and backups; this is not an encrypted credential vault.

## Deliberate limits

- Audio is disabled. Blue Iris exposes a combined audio permission that can include talk access, which does not fit this viewer's read-only account policy.
- PTZ, trigger buttons, administrative controls, clip deletion and clip export are unavailable.
- A sidebar entry may be visible to a user who is not permitted to open it. The server enforces access independently of sidebar visibility.
- The integration uses HTTP streaming supported by the installed UI3. It does not expose an unrestricted Blue Iris API or WebSocket tunnel.
- UI3 runs in an opaque-origin iframe (`sandbox="allow-scripts"`, without `allow-same-origin`). A response CSP applies the same sandbox when a proxy page is opened directly. It cannot read Home Assistant's DOM, local storage or cookies. Viewer preferences remain in memory and reset when the frame reloads. See [security design](docs/SECURITY.md).
- This is an independent community integration, not an official Blue Iris, Home Assistant or HACS product.

## Development and releases

Run the focused security suite with `python -m unittest discover -s tests -v` after installing the development requirements. Packaging and publication steps are in [the maintainer guide](docs/PUBLISHING.md).

HACS custom-repository installation and inclusion in HACS's default catalogue are separate steps. This source package does not claim an approved default listing.

## License and attribution

The integration's original source is supplied under the [MIT License](LICENSE). Blue Iris is a separate product. UI3 is developed by [bp2008](https://github.com/bp2008/ui3) under its own license and is loaded from your server rather than bundled in this repository. See [third-party notices](THIRD_PARTY_NOTICES.md).
