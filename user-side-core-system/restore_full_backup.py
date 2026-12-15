from __future__ import annotations

import hashlib
import argparse
import json
import shutil
import sqlite3
import tempfile
from pathlib import Path, PurePosixPath
from typing import Any

GENESIS_HASH = "0" * 64
EXPECTED_COLUMNS = (
    "file_id", "filename", "path", "version", "sha256",
    "source_type", "status", "updated_at", "parent_version_id",
)


class RestoreError(Exception):
    """Backup validation or restore operation failed."""


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_relative(raw: str) -> Path:
    posix = PurePosixPath(raw)
    if not raw or posix.is_absolute() or any(part in ("", ".", "..") for part in posix.parts):
        raise RestoreError(f"unsafe manifest path: {raw!r}")
    if "\\" in raw:
        raise RestoreError(f"non-portable manifest path: {raw!r}")
    return Path(*posix.parts)


def _verify_audit(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise RestoreError("audit.jsonl is missing")
    previous = GENESIS_HASH
    count = 0
    for count, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            raise RestoreError(f"blank audit line at record {count}")
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            raise RestoreError(f"invalid audit JSON at record {count}") from exc
        if record.get("sequence") != count:
            raise RestoreError(f"audit sequence mismatch at record {count}")
        if record.get("previous_hash") != previous:
            raise RestoreError(f"audit previous_hash mismatch at record {count}")
        supplied = record.get("entry_hash")
        body = {key: value for key, value in record.items() if key != "entry_hash"}
        canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        calculated = hashlib.sha256(canonical).hexdigest()
        if supplied != calculated:
            raise RestoreError(f"audit entry hash mismatch at record {count}")
        previous = supplied
    return {"valid": True, "records": count, "head_hash": previous}


def _verify_database(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise RestoreError("registry.db is missing")
    try:
        with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as conn:
            result = conn.execute("PRAGMA integrity_check").fetchone()
            if not result or str(result[0]).lower() != "ok":
                raise RestoreError(f"SQLite integrity_check failed: {result[0] if result else 'no result'}")
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "files" not in tables:
                raise RestoreError("registry.db has no files table")
            columns = tuple(row[1] for row in conn.execute("PRAGMA table_info(files)"))
            if columns != EXPECTED_COLUMNS:
                raise RestoreError(f"unexpected files schema: {columns!r}")
            rows = conn.execute(
                "SELECT file_id, filename, path, version, sha256, source_type, status, updated_at, parent_version_id FROM files"
            ).fetchall()
    except sqlite3.DatabaseError as exc:
        raise RestoreError(f"cannot read registry.db: {exc}") from exc
    return [dict(zip(EXPECTED_COLUMNS, row)) for row in rows]


def validate_backup(backup_dir: str | Path) -> dict[str, Any]:
    backup = Path(backup_dir).expanduser().resolve()
    if not backup.is_dir() or backup.is_symlink():
        raise RestoreError("backup source must be a real directory")
    for item in backup.rglob("*"):
        if item.is_symlink():
            raise RestoreError(f"backup contains symlink: {item}")

    manifest_path = backup / "backup-manifest.json"
    if not manifest_path.is_file():
        raise RestoreError("backup-manifest.json is missing")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RestoreError(f"invalid backup manifest: {exc}") from exc
    if manifest.get("backup_type") != "full_system_backup":
        raise RestoreError("unsupported backup_type")

    entries = manifest.get("files")
    if not isinstance(entries, list):
        raise RestoreError("manifest files must be a list")
    declared: dict[str, dict[str, Any]] = {}
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            raise RestoreError("invalid manifest file entry")
        rel = _safe_relative(entry["path"])
        key = rel.as_posix()
        if key in declared:
            raise RestoreError(f"duplicate manifest path: {key}")
        declared[key] = entry

    actual_files = {
        item.relative_to(backup).as_posix()
        for item in backup.rglob("*") if item.is_file() and item.name != "backup-manifest.json"
    }
    if actual_files != set(declared):
        missing = sorted(set(declared) - actual_files)
        extra = sorted(actual_files - set(declared))
        raise RestoreError(f"manifest/file-set mismatch; missing={missing}, extra={extra}")
    if manifest.get("file_count") is not None and manifest["file_count"] != len(declared):
        raise RestoreError("manifest file_count mismatch")

    for rel, entry in declared.items():
        file_path = backup / _safe_relative(rel)
        if entry.get("size_bytes") != file_path.stat().st_size:
            raise RestoreError(f"size mismatch: {rel}")
        expected = entry.get("sha256")
        if not isinstance(expected, str) or len(expected) != 64 or _sha256_file(file_path) != expected:
            raise RestoreError(f"SHA-256 mismatch: {rel}")

    required = {"registry.db", "audit.jsonl"}
    if not required.issubset(declared):
        raise RestoreError(f"required backup files missing: {sorted(required - set(declared))}")
    if not (backup / "vault").is_dir() or not (backup / "pending").is_dir():
        raise RestoreError("vault/ and pending/ directories are required")

    rows = _verify_database(backup / "registry.db")
    audit = _verify_audit(backup / "audit.jsonl")
    for row in rows:
        rel = _safe_relative(row["path"])
        if rel.parts[0] != "vault":
            raise RestoreError(f"registry path is outside vault: {row['path']}")
        raw = backup / rel
        if not raw.is_file() or _sha256_file(raw) != row["sha256"]:
            raise RestoreError(f"registry source missing or hash mismatch: {row['file_id']} v{row['version']}")

    for proposal_path in (backup / "pending").glob("*/proposal.json"):
        try:
            proposal = json.loads(proposal_path.read_text(encoding="utf-8"))
            filename = proposal.get("filename")
            if not isinstance(filename, str) or Path(filename).name != filename:
                raise RestoreError(f"unsafe pending filename: {proposal_path}")
            raw_path = proposal_path.parent / filename
            if not raw_path.is_file() or _sha256_file(raw_path) != proposal.get("sha256"):
                raise RestoreError(f"pending proposal hash mismatch: {proposal_path}")
        except json.JSONDecodeError as exc:
            raise RestoreError(f"invalid pending proposal: {proposal_path}") from exc

    return {
        "valid": True, "file_count": len(declared), "registry_records": len(rows),
        "audit_chain": audit, "sqlite_integrity_check": "ok",
        "manifest_sha256": _sha256_file(manifest_path),
    }


def restore_full_backup(backup_dir: str | Path, destination_root: str | Path) -> dict[str, Any]:
    backup = Path(backup_dir).expanduser().resolve()
    destination = Path(destination_root).expanduser().resolve()
    if destination == backup or destination in backup.parents or backup in destination.parents:
        raise RestoreError("restore destination must not overlap backup source")
    if destination.exists():
        raise FileExistsError(f"restore destination already exists: {destination}")

    validation = validate_backup(backup)
    destination.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=f".{destination.name}.restore-", dir=destination.parent))
    try:
        for name in ("registry.db", "audit.jsonl"):
            shutil.copy2(backup / name, stage / name)
        for name in ("vault", "pending"):
            shutil.copytree(backup / name, stage / name, symlinks=False)
        shutil.copy2(backup / "backup-manifest.json", stage / "backup-manifest.json")
        staged = validate_backup(stage)
        (stage / "backup-manifest.json").unlink()
        if destination.exists():
            raise FileExistsError(f"restore destination appeared during restore: {destination}")
        stage.rename(destination)
        return {"restored": True, "destination": str(destination),
                "validation": validation, "staged_validation": staged}
    except Exception:
        shutil.rmtree(stage, ignore_errors=True)
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate and restore a full backup into a new directory.")
    parser.add_argument("--backup", required=True)
    parser.add_argument("--destination", required=True)
    args = parser.parse_args()
    print(json.dumps(restore_full_backup(args.backup, args.destination), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
