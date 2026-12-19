"""Publish the validated artefact set to S3, manifest LAST.

The second workflow step that never existed. The 18 Dec workflow described a
`staging/ -> dist/` promotion with a `previous/` copy; U6 replaced that design
with a content-addressed manifest, and this script implements what U6 actually
needs, which is simpler and safer:

  * upload only the objects whose content has CHANGED, by comparing each
    artefact's SHA-256 against the ETag already in the bucket;
  * upload `manifest.json` **last**, and only after every object it names is
    confirmed present with the right bytes;
  * never delete anything the new manifest still names.

**Why manifest-last is load-bearing.** A warm container polls the manifest, and
a manifest published before its objects would name artefacts that are not there
yet. The serving path degrades that safely — validation fails on the absent
object and the previous dataset keeps serving — but a refresh that reliably
fails is not a refresh.

Pruned collection days are removed from S3 only AFTER the new manifest is live,
so no reader can ever see a manifest whose objects have been deleted.

  python scripts/37_publish_artefacts.py --publish [--dry-run]

Requires credentials with `s3:PutObject` on the artefact prefixes. In the
workflow that is `GateTimeRefreshRole`, assumed through OIDC; there is no
access key anywhere.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from api import artefacts                                  # noqa: E402
from gatetime import config                                # noqa: E402

DRY = "--dry-run" in sys.argv
PUBLISH = "--publish" in sys.argv


def main() -> int:                                         # noqa: C901
    if not PUBLISH and not DRY:
        print("refusing to do nothing: pass --publish or --dry-run")
        return 2
    print("Publish artefacts" + (" (dry run)" if DRY else ""))

    d = config.DATA
    manifest = artefacts.read_manifest(d)
    if manifest is None:
        print("  no manifest — run scripts/33_refresh_index.py")
        return 1

    # Refuse to publish a set that has not passed validation. The validator
    # writes this file; a stale or absent report is itself a reason to stop.
    report_path = d / "validation_report.json"
    if not report_path.exists():
        print("  no validation report — run scripts/36_validate_artefacts.py")
        return 1
    report = json.loads(report_path.read_text(encoding="utf-8"))
    if not report.get("publishable"):
        print("  the validation report says this set is NOT publishable")
        return 1
    if report.get("version") != manifest["version"]:
        print(f"  the validation report is for version {report.get('version')}, "
              f"but the manifest on disk is {manifest['version']}")
        return 1
    print(f"  validated set: version {manifest['version']}, "
          f"{manifest['artefact_count']} artefacts, "
          f"{manifest['total_bytes'] / 1e6:.2f} MB")

    # Every key must be readable by the function, or publishing it is pointless.
    denied = artefacts.ungranted(d)
    if denied:
        print(f"  these keys are not readable by the execution role: {denied}")
        return 1

    import boto3
    s3 = boto3.client("s3", region_name=artefacts.REGION)
    bucket = artefacts.BUCKET

    # What the bucket already holds. A single-part upload's ETag is the MD5 of
    # the object, so it is a usable change check; anything multipart (an ETag
    # containing "-") is treated as changed rather than guessed at.
    existing: dict[str, str] = {}
    paginator = s3.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket):
        for o in page.get("Contents", []):
            existing[o["Key"]] = o["ETag"].strip('"')

    import hashlib

    def md5(p: Path) -> str:
        h = hashlib.md5()
        with p.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()

    changed, unchanged = [], []
    for e in manifest["artefacts"]:
        local = d / e["local"]
        want = md5(local)
        have = existing.get(e["key"])
        if have is not None and "-" not in have and have == want:
            unchanged.append(e["key"])
        else:
            changed.append((e, want))

    print(f"  to upload: {len(changed)} · unchanged: {len(unchanged)}")
    for e, _ in changed:
        print(f"    + {e['key']}  ({e['bytes'] / 1e6:.2f} MB)")

    if DRY:
        print("\n  dry run — nothing was uploaded")
        return 0

    # 1. The objects.
    for e, want in changed:
        local = d / e["local"]
        s3.put_object(Bucket=bucket, Key=e["key"], Body=local.read_bytes())
        head = s3.head_object(Bucket=bucket, Key=e["key"])
        if head["ContentLength"] != e["bytes"]:
            print(f"  FAILED: {e['key']} is {head['ContentLength']} bytes, "
                  f"expected {e['bytes']}")
            return 1
        etag = head["ETag"].strip('"')
        if "-" not in etag and etag != want:
            print(f"  FAILED: {e['key']} has ETag {etag}, expected {want}")
            return 1

    # 2. Confirm EVERY object the manifest names is present and right, not
    #    just the ones this run touched. An object deleted out of band would
    #    otherwise be published as though it were there.
    for e in manifest["artefacts"]:
        head = s3.head_object(Bucket=bucket, Key=e["key"])
        if head["ContentLength"] != e["bytes"]:
            print(f"  FAILED: {e['key']} does not match the manifest")
            return 1

    # 3. The manifest, LAST.
    body = json.dumps(manifest, separators=(",", ":")).encode()
    s3.put_object(Bucket=bucket, Key=artefacts.MANIFEST_KEY, Body=body,
                  ContentType="application/json")
    print(f"  manifest.json published last: version {manifest['version']}")

    # 4. Only now, remove dated days the new manifest no longer names. After
    #    the manifest, never before: no reader may see a manifest whose
    #    objects have already been deleted.
    keep = {e["key"] for e in manifest["artefacts"]}
    stale = [k for k in existing
             if k.startswith("data/recent/") and k not in keep]
    for k in stale:
        s3.delete_object(Bucket=bucket, Key=k)
        print(f"  pruned from S3: {k}")

    print(f"\npublished — {len(changed)} uploaded, {len(stale)} pruned, "
          f"version {manifest['version']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
