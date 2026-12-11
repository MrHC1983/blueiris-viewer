"""Create deterministic source and manual-install archives from validated files."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import zipfile

from validate_package import ROOT, source_files, validate


def archive(path: Path, files: list[Path]) -> None:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as output:
        for file in files:
            info = zipfile.ZipInfo(str(file.relative_to(ROOT)), date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            output.writestr(info, file.read_bytes())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--draft", action="store_true", help="Permit unconfigured GitHub metadata; label archives as drafts")
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    errors = validate(release=not args.draft)
    if errors:
        raise SystemExit("\n".join(errors))
    version = json.loads((ROOT / "custom_components/blueiris_viewer/manifest.json").read_text())["version"]
    suffix = "-draft" if args.draft else ""
    args.output.mkdir(parents=True, exist_ok=True)
    source = list(source_files())
    runtime = [p for p in source if p.relative_to(ROOT).parts[0] == "custom_components"]
    runtime.extend(p for p in source if p.relative_to(ROOT).parts[0] == "docs")
    runtime.extend(ROOT / name for name in ("LICENSE", "THIRD_PARTY_NOTICES.md", "README.md"))
    outputs = [
        (args.output / f"BlueIris-Viewer-HACS-{version}{suffix}-source.zip", source),
        (args.output / f"BlueIris-Viewer-HACS-{version}{suffix}-install.zip", sorted(runtime)),
    ]
    checksums = []
    for path, files in outputs:
        archive(path, files)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        checksums.append(f"{digest}  {path.name}")
        print(f"{path.name}: {len(files)} files, {path.stat().st_size} bytes")
    checksum_path = args.output / "SHA256SUMS.txt"
    checksum_path.write_text("\n".join(checksums) + "\n")
    print(checksum_path)


if __name__ == "__main__":
    main()
