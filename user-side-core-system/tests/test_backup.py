from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from full_backup_exporter import export_full_backup


class FullSystemBackupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        os.environ["USER_SIDE_CORE_ROOT"] = str(self.root)
        os.environ["USER_SIDE_CORE_TOKEN"] = "backup-test-secret"
        import importlib
        import api
        importlib.reload(api)
        self.api = api
        self.api.core.ingest("BK-001", "doc.txt", "hello backup\n", "user_original")
        self.api.core.propose_update("BK-001", "draft.txt", "pending content\n")
        self.client = TestClient(api.app)
        token = base64.b64encode(b"user:backup-test-secret").decode()
        self.headers = {"Authorization": f"Basic {token}"}

    def tearDown(self):
        self.client.close()
        self.temp.cleanup()
        os.environ.pop("USER_SIDE_CORE_ROOT", None)
        os.environ.pop("USER_SIDE_CORE_TOKEN", None)

    def test_full_backup_exporter_includes_db_vault_pending_audit_and_hashes(self):
        out_dir = self.root.parent / (self.root.name + "-backup")
        manifest = export_full_backup(self.root, out_dir)
        self.assertEqual(manifest["backup_type"], "full_system_backup")
        self.assertEqual(manifest["sqlite_integrity_check"], "ok")
        self.assertTrue(manifest["audit_chain"]["valid"])

        paths = {entry["path"] for entry in manifest["files"]}
        self.assertIn("registry.db", paths)
        self.assertIn("audit.jsonl", paths)
        self.assertIn("vault/BK-001/v1/raw", paths)
        self.assertTrue(any(p.startswith("pending/") for p in paths))

        for entry in manifest["files"]:
            actual_hash = hashlib.sha256((out_dir / entry["path"]).read_bytes()).hexdigest()
            self.assertEqual(actual_hash, entry["sha256"])

        with sqlite3.connect(out_dir / "registry.db") as conn:
            count = conn.execute("SELECT COUNT(*) FROM files").fetchone()[0]
            self.assertEqual(count, 1)
        import shutil
        shutil.rmtree(out_dir)

    def test_existing_destination_is_preserved(self):
        out_dir = self.root.parent / (self.root.name + "-existing-backup")
        out_dir.mkdir()
        sentinel = out_dir / "keep.txt"
        sentinel.write_text("must survive", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            export_full_backup(self.root, out_dir)
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "must survive")
        import shutil
        shutil.rmtree(out_dir)

    def test_destination_inside_source_is_rejected_without_mutation(self):
        out_dir = self.root / "backup-inside-source"
        with self.assertRaises(ValueError):
            export_full_backup(self.root, out_dir)
        self.assertFalse(out_dir.exists())
        self.assertTrue((self.root / "vault/BK-001/v1/raw").is_file())

    def test_ui_backup_requires_auth_and_downloads_verified_zip(self):
        self.assertEqual(self.client.post("/ui/backup").status_code, 401)
        res = self.client.post("/ui/backup", headers=self.headers)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.headers["content-type"], "application/zip")
        with zipfile.ZipFile(io.BytesIO(res.content)) as zf:
            names = set(zf.namelist())
            self.assertIn("full-system-backup/backup-manifest.json", names)
            self.assertIn("full-system-backup/registry.db", names)
            self.assertIn("full-system-backup/audit.jsonl", names)
            self.assertIn("full-system-backup/vault/BK-001/v1/raw", names)
            manifest = json.loads(zf.read("full-system-backup/backup-manifest.json"))
            self.assertEqual(manifest["sqlite_integrity_check"], "ok")


if __name__ == "__main__":
    unittest.main(verbosity=2)
