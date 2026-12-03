# Maintainer guide

## Current publication state

This prepared source package is a release candidate. A public GitHub owner must be selected and its repository created before HACS custom-repository installation is available. The `REPOSITORY_OWNER` value is deliberately a placeholder, and the release validator refuses to publish-ready package it.

The original integration code has an MIT License prepared for community distribution. Confirm the copyright attribution and license choice before the first public release. UI3 and Blue Iris retain their own licenses; see the third-party notices.

## Prepare repository metadata

Run from the repository root, substituting the actual GitHub owner:

```sh
python tools/prepare_release.py --owner YOUR_GITHUB_ACCOUNT
python tools/validate_package.py --release
```

For an organisation repository, `--codeowner MAINTAINER` or `--codeowner ORGANISATION/TEAM` can identify the maintaining person or team. Use `--repository NAME` only if choosing a different repository name.

Create a public GitHub repository with issues enabled, a description and relevant topics such as `home-assistant`, `hacs`, `blue-iris`, `ui3` and `camera`. Enable private vulnerability reporting if available. Review all files before pushing; never copy a real Home Assistant configuration, app options, private camera screenshots or deployment credentials into the repository.

The integration uses the standard `custom_components/blueiris_viewer` layout. HACS downloads the component from that path. `hacs.json` intentionally does not enable `zip_release`; the generated install archive is for manual installation.

## Validate and release

```sh
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
python tools/validate_package.py --release
python tools/build_release.py
```

The source archive contains documentation, tests, tools and runtime code. The manual-install archive contains `custom_components/blueiris_viewer` and license/readme files. `SHA256SUMS.txt` records their checksums. Archives omit VCS data, Python caches and generated `dist` files. `--draft` permits unfinished ownership metadata and clearly labels the archives as drafts.

The release-hygiene validator detects common token formats, private network addresses and accidental deployment files. Its optional `--forbid-file /path/outside/repo.txt` accepts an untracked list of additional private literals. Do not commit that list. Automated checks are not a guarantee that every secret or private detail is detected.

On GitHub, wait for the unit tests, HACS validation and hassfest jobs to pass. HACS checks public repository metadata that cannot be verified while the repository is still local. A locally passing source check is not the same as a passing HACS service check.

Set the desired release version in `manifest.json`, update the changelog and testing evidence, then create a matching GitHub tag and **GitHub Release**. A tag by itself is not a published GitHub Release. Attach the install archive and checksum file if useful.

## Installing through HACS

Users can add the public repository to HACS as an **Integration** custom repository. This does not require the integration to be in HACS's default catalogue.

## Requesting a default HACS listing

Default catalogue inclusion is a separate review. Follow HACS's current submission instructions after the repository is public, valid and maintained. The owner or a major contributor submits the request. Do not describe the project as approved or searchable by default until HACS has actually accepted it.

Current references:

- Repository requirements: https://hacs.xyz/docs/publish/start/
- Integration structure and brand assets: https://hacs.xyz/docs/publish/integration/
- Validation action: https://hacs.xyz/docs/publish/action/
- Default listing: https://hacs.xyz/docs/publish/include/

## Compatibility maintenance

Test with the UI3 version installed alongside the target Blue Iris release. Never broaden an operation allowlist merely to suppress an error: review whether the command or extra field can mutate state. Add a focused regression for the actual request before supporting it.

Recheck Home Assistant authentication, refresh-token revocation and custom-panel APIs when increasing the minimum Home Assistant version. Keep the runtime independent of Supervisor so it can be exercised on a standalone Home Assistant Core test instance.
