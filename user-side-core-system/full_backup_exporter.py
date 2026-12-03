from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core import IntegrityError, UserSideCore


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def export_full_backup(root: str | Path, destination_dir: str | Path) -> dict[str, Any]:
    root_path = Path(root)
    dest = Path(destination_dir)
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True, exist_ok=True)

    core = UserSideCore(root_path)
    chain_status = core.verify_chain()

    try:
        # 1. Consistent SQLite online backup (WAL-safe)
        backup_db = dest / "registry.db"
        with sqlite3.connect(core.db_path, timeout=30) as src_conn:
            with sqlite3.connect(backup_db) as dst_conn:
                src_conn.backup(dst_conn)
        with sqlite3.connect(backup_db) as check_conn:
            integrity = check_conn.execute("PRAGMA integrity_check").fetchone()[0]
        if str(integrity).lower() != "ok":
            raise IntegrityError(f"SQLite backup integrity_check failed: {integrity}")

        # 2. Copy vault/ and pending/ recursively
        for folder_name in ("vault", "pending"):
            src_dir = root_path / folder_name
            dst_dir = dest / folder_name
            dst_dir.mkdir(parents=True, exist_ok=True)
            if src_dir.exists():
                for item in sorted(src_dir.rglob("*")):
                    if item.is_file():
                        rel = item.relative_to(src_dir)
                        target = dst_dir / rel
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(item, target)

        # 3. Copy raw audit.jsonl
        if core.audit_path.exists():
            shutil.copy2(core.audit_path, dest / "audit.jsonl")

        # 4. Build backup-manifest.json with SHA-256 and byte sizes
        manifest_files: list[dict[str, Any]] = []
        for item in sorted(dest.rglob("*")):
            if item.is_file() and item.name != "backup-manifest.json":
                rel_path = item.relative_to(dest).as_posix()
                manifest_files.append({
                    "path": rel_path,
                    "size_bytes": item.stat().st_size,
                    "sha256": _sha256_file(item),
                })

        manifest: dict[str, Any] = {
            "backup_type": "full_system_backup",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "sqlite_integrity_check": integrity,
            "audit_chain": chain_status,
            "file_count": len(manifest_files),
            "files": manifest_files,
        }
        (dest / "backup-manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return manifest
    except Exception:
        shutil.rmtree(dest, ignore_errors=True)
        raise
