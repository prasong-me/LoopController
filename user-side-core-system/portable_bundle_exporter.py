from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from pathlib import Path

from core import UserSideCore


def export_bundle(root: str | Path, file_ids: list[str], output: str | Path) -> dict:
    base = Path(root).expanduser().resolve()
    core = UserSideCore(base)
    records = core.list_registry()
    selected = [record for record in records if record["file_id"] in set(file_ids)]
    missing = sorted(set(file_ids) - {record["file_id"] for record in selected})
    if missing:
        raise ValueError(f"unknown file_id(s): {', '.join(missing)}")
    destination = Path(output).expanduser().resolve()
    destination.mkdir(parents=True, exist_ok=False)
    manifest = {"format": "user-side-core-portable-bundle-v1", "files": []}
    try:
        for record in selected:
            data = core.read_exact(record["file_id"], record["version"])
            target = destination / "files" / record["file_id"] / f"v{record['version']}" / "raw"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            manifest["files"].append({
                "file_id": record["file_id"], "filename": record["filename"],
                "version": record["version"], "bundle_path": str(target.relative_to(destination)),
                "sha256": hashlib.sha256(data).hexdigest(), "source_type": record["source_type"],
                "status": record["status"], "updated_at": record["updated_at"],
                "parent_version_id": record["parent_version_id"],
            })
        (destination / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        return manifest
    except Exception:
        shutil.rmtree(destination, ignore_errors=True)
        raise


def main():
    parser = argparse.ArgumentParser(description="Export selected immutable vault files for offline chat upload.")
    parser.add_argument("--root", default=str(Path(__file__).resolve().parent))
    parser.add_argument("--file-id", action="append", required=True, dest="file_ids")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    result = export_bundle(args.root, args.file_ids, args.output)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
