from __future__ import annotations

import base64
import os
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient


class UserSideCoreUITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        os.environ["USER_SIDE_CORE_ROOT"] = str(self.root)
        os.environ["USER_SIDE_CORE_TOKEN"] = "ui-test-secret"
        import importlib
        import api
        importlib.reload(api)
        self.api = api
        self.client = TestClient(api.app)
        token = base64.b64encode(b"user:ui-test-secret").decode()
        self.headers = {"Authorization": f"Basic {token}"}

    def tearDown(self):
        self.client.close()
        self.temp.cleanup()
        os.environ.pop("USER_SIDE_CORE_ROOT", None)
        os.environ.pop("USER_SIDE_CORE_TOKEN", None)

    def test_ui_requires_token(self):
        self.assertEqual(self.client.get("/ui").status_code, 401)

    def test_ui_renders_authenticated_registry_and_audit(self):
        response = self.client.get("/ui", headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertIn("Portable Bundle", response.text)
        self.assertIn("Audit Ledger", response.text)

    def test_ui_uploads_to_vault_and_registry(self):
        response = self.client.post("/ui/upload", headers=self.headers,
            data={"file_id": "UI-SOURCE", "source_type": "user_original", "version": "1"},
            files={"upload": ("source.txt", b"iPhone upload\n", "text/plain")})
        self.assertEqual(response.status_code, 200)
        self.assertTrue((self.root / "vault/UI-SOURCE/v1/raw").is_file())
        self.assertEqual(self.api.core.list_registry()[0]["file_id"], "UI-SOURCE")

    def test_ui_approves_verified_pending_proposal(self):
        proposal = self.api.core.propose_update("UI-APPROVAL", "approved.txt", "approved bytes")
        response = self.client.post("/ui/approve", headers=self.headers,
                                    data={"proposal_id": proposal["proposal_id"]})
        self.assertEqual(response.status_code, 200)
        self.assertTrue((self.root / "vault/UI-APPROVAL/v1/raw").is_file())
        self.assertTrue((self.root / proposal["path"]).is_file())

    def test_ui_bundle_download(self):
        self.api.core.ingest("UI-BUNDLE", "bundle.txt", "bundle bytes")
        response = self.client.post("/ui/bundle", headers=self.headers,
                                    data={"file_ids": "UI-BUNDLE"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "application/zip")
        self.assertTrue(response.content.startswith(b"PK"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
