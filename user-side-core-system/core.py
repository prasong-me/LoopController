from __future__ import annotations

import hashlib
import hmac
import json
import os
import shutil
import sqlite3
import tempfile
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

GENESIS_HASH = "0" * 64
VALID_STATUSES = {"DECLARED", "OBSERVED", "VERIFIED", "BLOCKED"}
COLUMNS = (
    "file_id", "filename", "path", "version", "sha256",
    "source_type", "status", "updated_at", "parent_version_id",
)


class CoreError(Exception):
    """Base error for fail-closed runtime operations."""


class NotFound(CoreError):
    """Requested registry record does not exist."""


class IntegrityError(CoreError):
    """Stored source or audit evidence failed integrity verification."""


class AccessDenied(CoreError):
    """Operation violates the configured access boundary."""


class UserSideCore:
    """Single runtime core shared by REST, MCP transports and CLI tooling."""

    def __init__(self, root: str | Path, api_token: str | None = None):
        self.root = Path(root).expanduser().resolve()
        self.vault = self.root / "vault"
        self.pending = self.root / "pending"
        self.db_path = self.root / "registry.db"
        self.audit_path = self.root / "audit.jsonl"
        self.api_token = api_token
        self._lock = threading.RLock()
        self.root.mkdir(parents=True, exist_ok=True)
        self.vault.mkdir(parents=True, exist_ok=True)
        self.pending.mkdir(parents=True, exist_ok=True)
        self._initialize()

    @staticmethod
    def _utc_now() -> str:
        return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=30)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA busy_timeout=30000")
            yield conn
        finally:
            conn.close()

    def _initialize(self) -> None:
        with self._connect() as conn:
            mode = conn.execute("PRAGMA journal_mode=WAL").fetchone()[0]
            if str(mode).lower() != "wal":
                raise CoreError(f"SQLite WAL mode unavailable: {mode}")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS files (
                    file_id TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    path TEXT NOT NULL UNIQUE,
                    version INTEGER NOT NULL CHECK(version >= 1),
                    sha256 TEXT NOT NULL CHECK(length(sha256) = 64),
                    source_type TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('DECLARED','OBSERVED','VERIFIED','BLOCKED')),
                    updated_at TEXT NOT NULL,
                    parent_version_id TEXT NULL,
                    PRIMARY KEY(file_id, version)
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_files_filename_version ON files(filename, version)")
            conn.commit()
        if not self.audit_path.exists():
            fd = os.open(self.audit_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.flush()
                os.fsync(stream.fileno())

    @staticmethod
    def _sha256(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()

    @staticmethod
    def _canonical(value: dict[str, Any]) -> bytes:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")

    def _audit_records(self) -> list[dict[str, Any]]:
        if not self.audit_path.exists():
            raise IntegrityError("audit.jsonl is missing")
        raw = self.audit_path.read_text(encoding="utf-8")
        records = []
        for number, line in enumerate(raw.splitlines(), 1):
            if not line.strip():
                raise IntegrityError(f"blank audit line at {number}")
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise IntegrityError(f"invalid audit JSON at line {number}") from exc
        return records

    def _append_audit(self, event_type: str, details: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self.verify_chain()
            records = self._audit_records()
            previous = records[-1]["entry_hash"] if records else GENESIS_HASH
            body = {
                "sequence": len(records) + 1,
                "timestamp": self._utc_now(),
                "event": event_type,
                "details": details,
                "previous_hash": previous,
            }
            entry_hash = self._sha256(self._canonical(body))
            record = {**body, "entry_hash": entry_hash}
            with self.audit_path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            return record

    def verify_chain(self) -> dict[str, Any]:
        with self._lock:
            records = self._audit_records()
            previous = GENESIS_HASH
            for expected_sequence, record in enumerate(records, 1):
                if record.get("sequence") != expected_sequence:
                    raise IntegrityError(f"audit sequence mismatch at record {expected_sequence}")
                if record.get("previous_hash") != previous:
                    raise IntegrityError(f"audit previous_hash mismatch at record {expected_sequence}")
                supplied = record.get("entry_hash")
                body = {key: value for key, value in record.items() if key != "entry_hash"}
                calculated = self._sha256(self._canonical(body))
                if supplied != calculated:
                    raise IntegrityError(f"audit entry hash mismatch at record {expected_sequence}")
                previous = supplied
            return {"valid": True, "records": len(records), "head_hash": previous}

    def ingest(self, file_id: str, filename: str, content: bytes | str,
               source_type: str = "user_original", status: str = "OBSERVED",
               version: int = 1, parent_version_id: str | None = None) -> dict[str, Any]:
        if status not in VALID_STATUSES:
            raise ValueError(f"invalid status: {status}")
        if not file_id or Path(file_id).name != file_id or file_id in {".", ".."}:
            raise ValueError("file_id must be a safe single path component")
        if not filename or Path(filename).name != filename:
            raise ValueError("filename must be a basename")
        if version < 1:
            raise ValueError("version must be >= 1")
        expected_parent = f"{file_id}:v{version - 1}" if version > 1 else None
        if parent_version_id != expected_parent:
            raise ValueError(f"parent_version_id must be {expected_parent!r} for version {version}")
        if version > 1:
            with self._connect() as conn:
                parent = conn.execute(
                    "SELECT 1 FROM files WHERE file_id=? AND version=?",
                    (file_id, version - 1),
                ).fetchone()
            if parent is None:
                raise CoreError("parent version record does not exist")
        data = content.encode("utf-8") if isinstance(content, str) else bytes(content)
        digest = self._sha256(data)
        relative = f"{file_id}/v{version}/raw"
        destination = (self.vault / relative).resolve()
        if self.vault not in destination.parents:
            raise AccessDenied("vault path traversal rejected")
        destination.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            if destination.exists():
                raise CoreError(f"immutable vault target already exists: {relative}")
            fd, temporary = tempfile.mkstemp(prefix=".ingest-", dir=str(destination.parent))
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, destination)
                record = {
                    "file_id": file_id, "filename": filename, "path": f"vault/{relative}",
                    "version": version, "sha256": digest, "source_type": source_type,
                    "status": status, "updated_at": self._utc_now(),
                    "parent_version_id": parent_version_id,
                }
                with self._connect() as conn:
                    conn.execute(
                        """INSERT INTO files
                        (file_id, filename, path, version, sha256, source_type, status, updated_at, parent_version_id)
                        VALUES (:file_id,:filename,:path,:version,:sha256,:source_type,:status,:updated_at,:parent_version_id)""",
                        record,
                    )
                    conn.commit()
                self._append_audit("Ingest", {"file_id": file_id, "version": version, "sha256": digest})
                return record
            except Exception:
                destination.unlink(missing_ok=True)
                if os.path.exists(temporary):
                    os.unlink(temporary)
                raise

    def list_registry(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT file_id, filename, path, version, sha256, source_type, status, updated_at, parent_version_id FROM files ORDER BY filename, file_id, version"
            ).fetchall()
        result = [dict(row) for row in rows]
        self._append_audit("Read", {"tool": "list_registry", "records": len(result)})
        return result

    def _get_record(self, file_id: str, version: int) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT file_id, filename, path, version, sha256, source_type, status, updated_at, parent_version_id FROM files WHERE file_id=? AND version=?",
                (file_id, version),
            ).fetchone()
        if row is None:
            raise NotFound(f"registry record not found: {file_id} v{version}")
        return dict(row)

    def _verified_bytes(self, record: dict[str, Any]) -> bytes:
        relative = Path(record["path"])
        if relative.is_absolute() or ".." in relative.parts or not relative.parts or relative.parts[0] != "vault":
            raise IntegrityError("registry path escapes vault")
        target = (self.root / relative).resolve()
        if self.vault not in target.parents or not target.is_file():
            raise IntegrityError("vault file missing or path invalid")
        data = target.read_bytes()
        actual = self._sha256(data)
        if actual != record["sha256"]:
            raise IntegrityError(f"SHA-256 mismatch for {record['file_id']} v{record['version']}")
        return data

    def read_exact(self, file_id: str, version: int) -> bytes:
        record = self._get_record(file_id, version)
        data = self._verified_bytes(record)
        self._append_audit("Read", {"tool": "read_exact", "file_id": file_id, "version": version, "sha256": record["sha256"]})
        return data

    def read_range(self, file_id: str, version: int, line_start: int, line_end: int) -> dict[str, Any]:
        if line_start < 1 or line_end < line_start:
            raise ValueError("line_start must be >= 1 and line_end >= line_start")
        record = self._get_record(file_id, version)
        data = self._verified_bytes(record)
        lines = data.decode("utf-8").splitlines(keepends=True)
        selected = "".join(lines[line_start - 1:line_end])
        self._append_audit("Read", {
            "tool": "read_range", "file_id": file_id, "version": version,
            "line_start": line_start, "line_end": line_end, "sha256": record["sha256"],
        })
        return {"file_id": file_id, "version": version, "line_start": line_start,
                "line_end": line_end, "content": selected, "sha256": record["sha256"]}

    def verify_hash(self, file_id: str, version: int) -> dict[str, Any]:
        record = self._get_record(file_id, version)
        data = self._verified_bytes(record)
        actual = self._sha256(data)
        result = {"file_id": file_id, "version": version, "valid": actual == record["sha256"],
                  "expected_sha256": record["sha256"], "actual_sha256": actual}
        self._append_audit("Verify", result)
        return result

    def propose_update(self, file_id: str, filename: str, content: bytes | str,
                       target_path: str | None = None, source_type: str = "ai_proposal",
                       metadata: dict[str, Any] | None = None) -> dict[str, Any]:
        if target_path:
            normalized = Path(target_path)
            if normalized.is_absolute() or ".." in normalized.parts or (normalized.parts and normalized.parts[0] == "vault"):
                self._append_audit("Reject", {"tool": "propose_update", "reason": "direct vault write attempt", "target_path": target_path})
                raise AccessDenied("propose_update rejects direct writes to vault/")
        if not file_id or Path(file_id).name != file_id or not filename or Path(filename).name != filename:
            raise ValueError("file_id and filename must be safe basenames")
        data = content.encode("utf-8") if isinstance(content, str) else bytes(content)
        digest = self._sha256(data)
        proposal_id = f"{file_id}-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}"
        folder = self.pending / proposal_id
        folder.mkdir(parents=True, exist_ok=False)
        raw_path = folder / filename
        try:
            with raw_path.open("xb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            record = {
                "proposal_id": proposal_id, "file_id": file_id, "filename": filename,
                "path": str(raw_path.relative_to(self.root)), "sha256": digest,
                "source_type": source_type, "status": "DECLARED", "updated_at": self._utc_now(),
                "metadata": metadata or {},
            }
            manifest = folder / "proposal.json"
            manifest.write_text(json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            self._append_audit("Propose", {"proposal_id": proposal_id, "file_id": file_id, "sha256": digest, "status": "DECLARED"})
            return record
        except Exception:
            shutil.rmtree(folder, ignore_errors=True)
            raise

    def require_token(self, token: str | None) -> None:
        if not self.api_token or not token or not hmac.compare_digest(hashlib.sha256(token.encode()).digest(), hashlib.sha256(self.api_token.encode()).digest()):
            raise AccessDenied("missing or invalid bearer token")
