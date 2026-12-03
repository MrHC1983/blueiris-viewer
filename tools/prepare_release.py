"""Set public repository metadata; no network calls or publication are performed."""

from __future__ import annotations

import argparse
import json
import re

from validate_package import ROOT


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner", required=True, help="GitHub user or organisation")
    parser.add_argument("--repository", default="blueiris-viewer")
    parser.add_argument("--codeowner", help="Maintaining GitHub user/team; defaults to owner")
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?", args.owner):
        parser.error("Invalid GitHub owner")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", args.repository) or args.repository in {".", ".."}:
        parser.error("Invalid repository name")
    maintainer = (args.codeowner or args.owner).lstrip("@")
    if not re.fullmatch(r"[A-Za-z0-9-]+(?:/[A-Za-z0-9-]+)?", maintainer):
        parser.error("Invalid codeowner")
    url = f"https://github.com/{args.owner}/{args.repository}"
    path = ROOT / "custom_components/blueiris_viewer/manifest.json"
    manifest = json.loads(path.read_text())
    old_url = manifest.get("documentation", "https://github.com/REPOSITORY_OWNER/blueiris-viewer").rstrip("/")
    manifest.update(documentation=url, issue_tracker=url + "/issues", codeowners=["@" + maintainer])
    path.write_text(json.dumps(manifest, indent=2) + "\n")
    readme = ROOT / "README.md"
    readme.write_text(readme.read_text().replace(old_url, url).replace("https://github.com/REPOSITORY_OWNER/blueiris-viewer", url))
    (ROOT / ".github/CODEOWNERS").write_text(f"* @{maintainer}\n")
    print(f"Prepared metadata for {url}. Nothing has been published.")
    print("Next: python tools/validate_package.py --release")


if __name__ == "__main__":
    main()
