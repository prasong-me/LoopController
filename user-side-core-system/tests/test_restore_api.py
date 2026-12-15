from __future__ import annotations

import base64
import io
import os
import tempfile
import unittest
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient
from core import UserSideCore
from full_backup_exporter import export_full_backup


class FullBackupRestoreAPITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "runtime"
        self.root.mkdir()
        os.environ["USER_SIDE_CORE_ROOT"] = str(self.root)
        os.environ["USER_SIDE_CORE_TOKEN"] = "restore-api-test-secret"
        import importlib
        import api
        importlib.reload(api)
        self.api = api
        self.client = TestClient(api.app)
        token = base64.b64encode(b"user:restore-api-test-secret").decode()
        self.headers = {"Authorization": f"Basic {token}"}

        self.source = Path(self.temp.name) / "source"
        source_core = UserSideCore(self.source)
        source_core.ingest("RESTORE-001", "original.txt", b"original source bytes\n")
        backup_dir = Path(self.temp.name) / "backup"
        export_full_backup(self.source, backup_dir)
        self.archive = io.BytesIO()
        with zipfile.ZipFile(self.archive, "w", zipfile.ZIP_DEFLATED) as archive:
            for item in sorted(backup_dir.rglob("*")):
                if item.is_file():
                    archive.write(item, Path("full-system-backup") / item.relative_to(backup_dir))
        self.archive.seek(0)

    def tearDown(self):
        self.client.close()
        self.temp.cleanup()
        os.environ.pop("USER_SIDE_CORE_ROOT", None)
        os.environ.pop("USER_SIDE_CORE_TOKEN", None)

    def test_restore_requires_authentication(self):
        self.archive.seek(0)
        response = self.client.post(
            "/ui/restore",
            files={"backup": ("backup.zip", self.archive.getvalue(), "application/zip")},
        )
        self.assertEqual(response.status_code, 401)

    def test_restore_creates_separate_verified_candidate_without_touching_active_root(self):
        self.archive.seek(0)
        response = self.client.post(
            "/ui/restore",
            headers=self.headers,
            files={"backup": ("backup.zip", self.archive.getvalue(), "application/zip")},
        )
        self.assertEqual(response.status_code, 200, response.text)
        candidates = list((self.root / "restore-candidates").iterdir())
        self.assertEqual(len(candidates), 1)
        restored = candidates[0]
        self.assertEqual(
            (restored / "vault/RESTORE-001/v1/raw").read_bytes(),
            b"original source bytes\n",
        )
        self.assertTrue((restored / "registry.db").is_file())
        self.assertTrue((restored / "audit.jsonl").is_file())
        self.assertFalse((self.root / "vault/RESTORE-001").exists())

    def test_restore_rejects_zip_path_traversal(self):
        payload = io.BytesIO()
        with zipfile.ZipFile(payload, "w") as archive:
            archive.writestr("../../escape.txt", "must not be written")
        response = self.client.post(
            "/ui/restore",
            headers=self.headers,
            files={"backup": ("malicious.zip", payload.getvalue(), "application/zip")},
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse((self.root.parent / "escape.txt").exists())
        self.assertFalse((self.root / "restore-candidates").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
