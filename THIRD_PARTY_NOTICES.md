# Third-party notices

## Blue Iris

Blue Iris is a separate video-security product from Perspective Software. This integration requires the user's existing Blue Iris installation and does not include a Blue Iris installer, executable, product license, activation data or camera firmware.

- Product: https://blueirissoftware.com/
- Manual: https://blueirissoftware.com/BlueIris.PDF

The Blue Iris name identifies the product this integration connects to. No endorsement or affiliation is implied. Users remain responsible for licensing their Blue Iris installation.

## UI3

UI3 is developed by bp2008 and its contributors. Its upstream repository identifies the GNU Lesser General Public License, version 3. Its own notices and any component-specific licenses continue to apply.

- Source and project: https://github.com/bp2008/ui3
- Upstream license: https://github.com/bp2008/ui3/blob/master/LICENSE
- GNU LGPL v3: https://www.gnu.org/licenses/lgpl-3.0.html
- Incorporated GNU GPL v3 terms: https://www.gnu.org/licenses/gpl-3.0.html

This repository does not vendor UI3 pages, JavaScript bundles, fonts, codecs or media assets. At runtime it reads the UI3 version installed on the user's Blue Iris server. It preserves the UI3 About and copyright/license notices.

The integration rewrites local resource paths and session values while proxying, and appends viewer defaults that open alerts, clear remembered Blue Iris credentials and hide unavailable controls. The transformation source is included in `custom_components/blueiris_viewer/proxy.py`. These transformations do not transfer ownership of UI3 or remove its license requirements. Anyone redistributing UI3 or transformed copies must comply with the applicable upstream terms, including source and notice obligations.

Use the UI3 version supplied with the installed Blue Iris release. This integration does not silently replace it with an unrelated latest version.

## Home Assistant, HACS and Python dependencies

Home Assistant, HACS and their dependencies remain separate projects under their own licenses. The integration relies on the Home Assistant runtime's HTTP libraries and does not bundle those projects. The original integration source and its own icon are covered by the repository's MIT License.
