"""Validate repository layout and obvious accidental private-data inclusion.

This is a release hygiene check, not a substitute for a security review.
Run with --release after configuring the real public GitHub owner.
"""

from __future__ import annotations

import argparse
import ast
import ipaddress
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
DOMAIN = "blueiris_viewer"
IGNORED = {".git", "__pycache__", ".pytest_cache", ".ruff_cache", ".venv", "venv", "dist", "node_modules"}
FORBIDDEN_NAMES = {"deployment.json", "options.json", "secrets.yaml", "configuration.yaml", ".env", ".storage"}
IP_RE = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")
TOKEN_RE = re.compile(r"(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,}|eyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,})")
DOC_NETS = tuple(ipaddress.ip_network(x) for x in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24"))


def source_files():
    """Yield the same sorted, symlink-free file set used for release archives."""
    for path in sorted(ROOT.rglob("*")):
        relative = path.relative_to(ROOT)
        if any(part in IGNORED for part in relative.parts):
            continue
        if path.is_symlink():
            raise ValueError(f"Symlink not allowed in source package: {relative}")
        if path.is_file():
            yield path


def validate(*, release: bool = False, forbidden: tuple[str, ...] = ()) -> list[str]:
    errors: list[str] = []
    component = ROOT / "custom_components" / DOMAIN
    directories = sorted(p.name for p in component.parent.iterdir() if p.is_dir() and p.name not in IGNORED)
    if directories != [DOMAIN]:
        errors.append("custom_components must contain exactly blueiris_viewer")
    required = [
        "docs/TESTING.md", "README.md", "LICENSE", "THIRD_PARTY_NOTICES.md", "hacs.json",
        f"custom_components/{DOMAIN}/__init__.py",
        f"custom_components/{DOMAIN}/manifest.json",
        f"custom_components/{DOMAIN}/config_flow.py",
        f"custom_components/{DOMAIN}/strings.json",
        f"custom_components/{DOMAIN}/translations/en.json",
        f"custom_components/{DOMAIN}/frontend/panel.js",
        f"custom_components/{DOMAIN}/brand/icon.png",
    ]
    for name in required:
        if not (ROOT / name).is_file():
            errors.append(f"Missing {name}")
    try:
        manifest = json.loads((component / "manifest.json").read_text())
        for key in ("domain", "documentation", "issue_tracker", "codeowners", "name", "version"):
            if not manifest.get(key):
                errors.append(f"Manifest missing {key}")
        if manifest.get("domain") != DOMAIN or manifest.get("config_flow") is not True:
            errors.append("Manifest domain/config_flow does not match this integration")
        if release:
            for key in ("documentation", "issue_tracker"):
                value = manifest.get(key, "")
                if "REPOSITORY_OWNER" in value or not value.startswith("https://github.com/"):
                    errors.append(f"Set a real public GitHub URL for {key}")
            if any("REPOSITORY_OWNER" in owner for owner in manifest.get("codeowners", [])):
                errors.append("Set a real GitHub codeowner")
        hacs = json.loads((ROOT / "hacs.json").read_text())
        if not hacs.get("name") or not hacs.get("homeassistant") or hacs.get("render_readme") is not True:
            errors.append("HACS metadata is incomplete")
    except (OSError, ValueError) as exc:
        errors.append(f"Cannot read metadata: {exc}")
    try:
        files = list(source_files())
    except ValueError as exc:
        return errors + [str(exc)]
    for path in files:
        relative = path.relative_to(ROOT)
        if any(part in FORBIDDEN_NAMES for part in relative.parts):
            errors.append(f"Private deployment file: {relative}")
        if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".ico"}:
            if not (relative.parts[:3] == ("custom_components", DOMAIN, "brand")):
                errors.append(f"Review/remove non-brand image before release: {relative}")
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            errors.append(f"Unexpected binary file: {relative}")
            continue
        if path.suffix == ".json":
            try:
                json.loads(text)
            except ValueError:
                errors.append(f"Invalid JSON: {relative}")
        if path.suffix == ".py":
            try:
                ast.parse(text, filename=str(relative))
            except SyntaxError as exc:
                errors.append(f"Python syntax: {relative}:{exc.lineno}")
        if TOKEN_RE.search(text) or re.search(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----", text):
            errors.append(f"Possible secret in {relative}")
        for match in IP_RE.finditer(text):
            try:
                addr = ipaddress.ip_address(match.group())
            except ValueError:
                continue  # Version numbers can resemble IP addresses.
            if addr.is_private and not addr.is_loopback and not addr.is_unspecified and not any(addr in net for net in DOC_NETS):
                errors.append(f"Private network address in {relative}")
                break
        if any(value and value.casefold() in text.casefold() for value in forbidden):
            errors.append(f"Private denylist match in {relative}")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", action="store_true")
    parser.add_argument("--forbid-file", type=Path, help="Private, untracked file containing one sensitive literal per line")
    args = parser.parse_args()
    forbidden = tuple(args.forbid_file.read_text().splitlines()) if args.forbid_file else ()
    errors = validate(release=args.release, forbidden=forbidden)
    for error in errors:
        print(f"ERROR: {error}", file=sys.stderr)
    if errors:
        return 1
    print("Package layout, metadata, Python syntax and release hygiene checks passed.")
    if not args.release:
        print("Public GitHub ownership was not checked; use --release before publishing.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
