# Installation and account setup

## 1. Create a dedicated Blue Iris user

In the Blue Iris console, open **Settings → Users** and create a new account such as `ha_viewer`. Give it a strong, unique password. Do not reuse a person's account or your administrator account.

Blue Iris labels vary between releases. Configure the equivalent settings below:

| Permission | Setting |
| --- | --- |
| Account enabled | On |
| Administrator / remote administration | Off |
| View recordings / clips | On |
| Create or export clips | Off |
| Change profiles | Off |
| PTZ / camera control | Off |
| Audio listen/talk | Off |
| Per-camera administration | Off |
| Cameras and camera groups | Only those you want the viewer to show |
| Recording age / retention visibility | Whatever retained history you want viewers to access |

If appropriate for your network, restrict the account to LAN access. Home Assistant must still be able to reach it; account restrictions apply to Home Assistant's source address, not the remote viewer's phone.

The integration verifies the permission fields exposed by the Blue Iris login response. It cannot inspect every native console setting. Keep per-camera administration and any newer control permissions disabled in Blue Iris as well. Unknown commands and unexpected fields are refused by the proxy.

## 2. Install the integration

### Through HACS

Add this public GitHub repository under **HACS → Custom repositories**, category **Integration**. Download Blue Iris Viewer and restart Home Assistant.

### Manually

Copy the `blueiris_viewer` directory into:

```text
config/custom_components/blueiris_viewer/
```

The resulting directory must directly contain `manifest.json` and `__init__.py`. Restart Home Assistant after copying it.

## 3. Configure the viewer

Use **Settings → Devices & services → Add integration → Blue Iris Viewer**. Supply:

| Setting | Meaning |
| --- | --- |
| Server URL | The Blue Iris web-server base URL reachable from Home Assistant, for example `http://blueiris.local:8100` |
| Username and password | The dedicated viewing-only Blue Iris account |
| Verify SSL certificate | Enabled by default; use a valid certificate or trusted certificate authority for HTTPS |
| Sidebar title | The name shown in Home Assistant |
| Allowed Home Assistant users | An explicit selection of users who may open the viewer |

Select at least one permitted user explicitly; setup does not automatically grant access to every administrator or household member. Adding another Home Assistant user later does not automatically grant viewer access.

Do not include credentials, query parameters or fragments in the server URL. Use Home Assistant's integration configuration for credentials.

Open the sidebar panel. Blue Iris sign-in is automatic after Home Assistant authenticates you. Choose a camera and use UI3's alerts/recordings controls to find the footage you want.

## Changing access or credentials

Use the integration's configuration/options flow to change the allowed users or sidebar settings. Changes reload the integration and invalidate its existing viewer sessions. Reopen the panel after the update.

If Blue Iris reports invalid credentials, Home Assistant will request reauthentication. Supply the updated dedicated account password; do not switch to an administrator account to work around an error.

Removing the integration removes its sidebar panel and invalidates its viewer sessions. Remove its files separately through HACS or manual file management if you also want to uninstall the code.

## Troubleshooting

### Cannot connect during setup

Check the URL from the Home Assistant host and confirm the Blue Iris web server is enabled. A URL reachable from a laptop may not be reachable from a Home Assistant container. Check routing, firewall rules and any reverse proxy in front of Blue Iris.

### Account rejected as unsuitable

Ensure the dedicated account is non-administrative, can view clips, and has profile changes, PTZ, audio and clip creation disabled. A valid password alone is not sufficient. Supported Blue Iris permission fields must be present so the integration can check them.

### Access denied

An administrator should check the integration's allowed-user list. Sidebar visibility does not grant access. Reopen the panel after changing permissions or after logging in with a different Home Assistant account.

### The panel stops after signing out or changing users

This is intentional. Viewer cookies are bound to the Home Assistant refresh session that created them. Log in and open the panel again to obtain a new viewer session.

### Live cameras work but recordings are empty

Confirm Blue Iris has retained recordings/alerts for that camera, the dedicated account can view clips, and its permitted clip age and camera/group restrictions include the footage. The integration does not create motion recordings or change your recording settings.

### A UI3 function is refused

The viewer accepts a defined set of playback operations. A new UI3 version may introduce a legitimate request that needs review. File an issue with the UI3/Blue Iris versions, operation and a redacted error. Do not post passwords, session cookies, Home Assistant tokens, private recordings or a full unredacted network archive.

### Using HTTPS or remote Home Assistant access

The browser requests media through the Home Assistant origin, so it does not need direct access to Blue Iris. Respect Home Assistant's normal remote-access and local-only user rules. The Blue Iris connection from Home Assistant uses the configured HTTP/HTTPS URL. HTTPS certificate verification is enabled by default.

Check [tested compatibility](TESTING.md) before relying on a particular remote-access, reverse-proxy or mobile environment. Designed behaviour and an executed acceptance test are reported separately.
