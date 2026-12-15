from __future__ import annotations

import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from restore_full_backup import RestoreError, restore_full_backup, validate_backup


COLUMNS = ("file_id", "filename", "path", "version", "sha256", "source_type", "status", "updated_at", "parent_version_id")


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _audit_record() -> dict:
    body = {"sequence": 1, "timestamp": "2026-12-16T00:00:00Z", "event": "Ingest",
            "details": {"file_id": "DOC-1"}, "previous_hash": "0" * 64}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return {**body, "entry_hash": hashlib.sha256(canonical).hexdigest()}


class RestoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.backup = self.base / "backup"
        (self.backup / "vault/DOC-1/v1").mkdir(parents=True)
        (self.backup / "pending").mkdir()
        raw = b"immutable original source\n"
        (self.backup / "vault/DOC-1/v1/raw").write_bytes(raw)
        proposal_dir = self.backup / "pending/P-1"
        proposal_dir.mkdir()
        proposal = b"proposal source\n"
        (proposal_dir / "draft.txt").write_bytes(proposal)
        (proposal_dir / "proposal.json").write_text(json.dumps({
            "proposal_id": "P-1", "file_id": "DOC-1", "filename": "draft.txt",
            "sha256": hashlib.sha256(proposal).hexdigest()}), encoding="utf-8")
        with sqlite3.connect(self.backup / "registry.db") as conn:
            conn.execute("""CREATE TABLE files (
                file_id TEXT NOT NULL, filename TEXT NOT NULL, path TEXT NOT NULL UNIQUE,
                version INTEGER NOT NULL, sha256 TEXT NOT NULL, source_type TEXT NOT NULL,
                status TEXT NOT NULL, updated_at TEXT NOT NULL, parent_version_id TEXT NULL,
                PRIMARY KEY(file_id, version))""")
            conn.execute("INSERT INTO files VALUES (?,?,?,?,?,?,?,?,?)", (
                "DOC-1", "original.txt", "vault/DOC-1/v1/raw", 1,
                hashlib.sha256(raw).hexdigest(), "user_original", "OBSERVED",
                "2026-12-16T00:00:00Z", None))
        (self.backup / "audit.jsonl").write_text(
            json.dumps(_audit_record(), ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n",
            encoding="utf-8")
        entries = [{"path": p.relative_to(self.backup).as_posix(), "size_bytes": p.stat().st_size, "sha256": _sha(p)}
                   for p in sorted(self.backup.rglob("*")) if p.is_file()]
        (self.backup / "backup-manifest.json").write_text(json.dumps({
            "backup_type": "full_system_backup", "files": entries, "file_count": len(entries),
            "sqlite_integrity_check": "ok", "audit_chain": {"valid": True, "records": 1}}), encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def test_validate_and_restore_full_tree(self):
        self.assertTrue(validate_backup(self.backup)["valid"])
        destination = self.base / "restored"
        result = restore_full_backup(self.backup, destination)
        self.assertTrue(result["restored"])
        self.assertEqual((destination / "vault/DOC-1/v1/raw").read_bytes(), b"immutable original source\n")
        self.assertTrue((destination / "pending/P-1/draft.txt").is_file())
        with sqlite3.connect(destination / "registry.db") as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM files").fetchone()[0], 1)
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.assertTrue((destination / "audit.jsonl").is_file())

    def test_tampered_payload_fails_before_restore(self):
        (self.backup / "vault/DOC-1/v1/raw").write_text("tampered", encoding="utf-8")
        with self.assertRaises(RestoreError):
            restore_full_backup(self.backup, self.base / "restored")
        self.assertFalse((self.base / "restored").exists())

    def test_existing_destination_is_preserved(self):
        destination = self.base / "existing"
        destination.mkdir()
        sentinel = destination / "keep.txt"
        sentinel.write_text("keep", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            restore_full_backup(self.backup, destination)
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "keep")

    def test_manifest_path_traversal_rejected(self):
        path = self.backup / "backup-manifest.json"
        manifest = json.loads(path.read_text(encoding="utf-8"))
        manifest["files"].append({"path": "../escape", "size_bytes": 0, "sha256": "0" * 64})
        path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaises(RestoreError):
            validate_backup(self.backup)

    def test_audit_tampering_rejected(self):
        path = self.backup / "audit.jsonl"
        path.write_text(path.read_text().replace('"Ingest"', '"Reject"'), encoding="utf-8")
        manifest_path = self.backup / "backup-manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        entry = next(x for x in manifest["files"] if x["path"] == "audit.jsonl")
        entry.update(size_bytes=path.stat().st_size, sha256=_sha(path))
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaises(RestoreError):
            validate_backup(self.backup)


if __name__ == "__main__":
    unittest.main(verbosity=2)
