"""A2 — zip the deployment package, with POSIX permissions Lambda can use.

Run under Linux (WSL) so the permission bits are real: a zip written on Windows
carries no POSIX mode, and Lambda has been known to unpack those files
unreadable. Every entry is written explicitly at 0644, or 0755 for shared
objects and directories.

  python3.12 scripts/a2_build_zip.py <pkg-dir> <out.zip>
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import sys
import zipfile
from pathlib import Path


def main(pkg: str, out: str) -> int:
    root = Path(pkg).resolve()
    target = Path(out).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target.unlink()

    files = sorted(p for p in root.rglob("*") if p.is_file())
    unzipped = sum(p.stat().st_size for p in files)

    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED,
                         compresslevel=9) as z:
        for p in files:
            rel = p.relative_to(root).as_posix()
            info = zipfile.ZipInfo(rel, date_time=(2026, 12, 18, 0, 0, 0))
            executable = p.suffix == ".so" or ".so." in p.name
            mode = 0o755 if executable else 0o644
            info.external_attr = (stat.S_IFREG | mode) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, p.read_bytes())

    zipped = target.stat().st_size
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    print(json.dumps({
        "zip": str(target),
        "files": len(files),
        "unzipped_bytes": unzipped,
        "unzipped_mb": round(unzipped / 1024 / 1024, 1),
        "zipped_bytes": zipped,
        "zipped_mb": round(zipped / 1024 / 1024, 1),
        "sha256": digest,
        "under_250_mb_unzipped": unzipped < 250 * 1024 * 1024,
        "needs_s3_upload": zipped > 50 * 1024 * 1024,
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1], sys.argv[2]))
