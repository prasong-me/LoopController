from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
from contextlib import closing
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


def _reject_symlinks(source: Path) -> None:
    if not source.exists():
        return
    for item in source.rglob("*"):
        if item.is_symlink():
            raise IntegrityError(f"Backup source contains a symlink: {item}")


def export_full_backup(root: str | Path, destination_dir: str | Path) -> dict[str, Any]:
    root_path = Path(root).expanduser().resolve()
    dest = Path(destination_dir).expanduser().resolve()

    # Source and destination must be disjoint. Never delete or overwrite an
    # existing destination; callers must choose a fresh backup directory.
    if dest == root_path or root_path in dest.parents or dest in root_path.parents:
        raise ValueError("Backup destination must not overlap the source root")
    if dest.exists():
        raise FileExistsError(f"Backup destination already exists: {dest}")

    dest.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=f".{dest.name}.staging-", dir=dest.parent))
    try:
        core = UserSideCore(root_path)
        chain_status = core.verify_chain()

        for folder_name in ("vault", "pending"):
            src_dir = root_path / folder_name
            _reject_symlinks(src_dir)

        # 1. Consistent SQLite online backup (WAL-safe).
        backup_db = stage / "registry.db"
        with closing(sqlite3.connect(core.db_path, timeout=30)) as src_conn:
            with closing(sqlite3.connect(backup_db)) as dst_conn:
                src_conn.backup(dst_conn)
        with closing(sqlite3.connect(backup_db)) as check_conn:
            integrity = check_conn.execute("PRAGMA integrity_check").fetchone()[0]
        if str(integrity).lower() != "ok":
            raise IntegrityError(f"SQLite backup integrity_check failed: {integrity}")

        # 2. Copy vault/ and pending/ recursively, refusing symlinks.
        for folder_name in ("vault", "pending"):
            src_dir = root_path / folder_name
            dst_dir = stage / folder_name
            dst_dir.mkdir(parents=True, exist_ok=True)
            if src_dir.exists():
                for item in sorted(src_dir.rglob("*")):
                    if item.is_symlink():
                        raise IntegrityError(f"Backup source contains a symlink: {item}")
                    if item.is_file():
                        rel = item.relative_to(src_dir)
                        target = dst_dir / rel
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(item, target)

        # 3. Copy raw audit ledger.
        if core.audit_path.exists():
            if core.audit_path.is_symlink():
                raise IntegrityError("audit.jsonl must not be a symlink")
            shutil.copy2(core.audit_path, stage / "audit.jsonl")

        # 4. Build manifest with SHA-256 and byte sizes.
        manifest_files: list[dict[str, Any]] = []
        for item in sorted(stage.rglob("*")):
            if item.is_file() and item.name != "backup-manifest.json":
                rel_path = item.relative_to(stage).as_posix()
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
        (stage / "backup-manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        # Publish only after every component and the manifest are complete.
        if dest.exists():
            raise FileExistsError(f"Backup destination appeared during export: {dest}")
        os.rename(stage, dest)
        return manifest
    except Exception:
        shutil.rmtree(stage, ignore_errors=True)
        raise
