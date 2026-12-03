import json
import os
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from core import AccessDenied, IntegrityError, UserSideCore
from api import app, core as api_core
from portable_bundle_exporter import export_bundle


class UserSideCoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.core = UserSideCore(self.root, "test-secret")

    def tearDown(self):
        self.temp.cleanup()

    def ingest(self):
        return self.core.ingest("doc-001", "source.txt", "alpha\nbeta\ngamma\n", "spec")

    def test_database_wal_foreign_keys_and_ingest(self):
        record = self.ingest()
        with self.core._connect() as conn:
            self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0].lower(), "wal")
            self.assertEqual(conn.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            columns = [r[1] for r in conn.execute("PRAGMA table_info(files)")]
            self.assertEqual(columns, ["file_id", "filename", "path", "version", "sha256", "source_type", "status", "updated_at", "parent_version_id"])
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM files").fetchone()[0], 1)
            pk_columns = [r[1] for r in conn.execute("PRAGMA table_info(files)") if r[5]]
            self.assertEqual(pk_columns, ["file_id", "version"])
        self.assertTrue((self.root / record["path"]).is_file())

    def test_version_lineage_uses_stable_file_id(self):
        self.ingest()
        second = self.core.ingest("doc-001", "source.txt", "version two\n", "spec",
                                  version=2, parent_version_id="doc-001:v1")
        self.assertEqual(second["file_id"], "doc-001")
        self.assertEqual(second["parent_version_id"], "doc-001:v1")
        self.assertEqual(self.core.read_exact("doc-001", 2), b"version two\n")

    def test_five_tools(self):
        self.ingest()
        rows = self.core.list_registry()
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(rows[0]), 9)
        self.assertEqual(self.core.read_exact("doc-001", 1), b"alpha\nbeta\ngamma\n")
        self.assertEqual(self.core.read_range("doc-001", 1, 2, 3)["content"], "beta\ngamma\n")
        self.assertTrue(self.core.verify_hash("doc-001", 1)["valid"])
        proposal = self.core.propose_update("doc-001", "source.txt", "changed\n")
        self.assertEqual(proposal["status"], "DECLARED")
        self.assertTrue((self.root / proposal["path"]).is_file())
        self.assertEqual((self.root / "vault/doc-001/v1/raw").read_text(), "alpha\nbeta\ngamma\n")
        self.assertTrue(self.core.verify_chain()["valid"])

    def test_negative_vault_tamper_fail_closed(self):
        self.ingest()
        (self.root / "vault/doc-001/v1/raw").write_text("tampered")
        with self.assertRaises(IntegrityError):
            self.core.read_exact("doc-001", 1)
        with self.assertRaises(IntegrityError):
            self.core.verify_hash("doc-001", 1)

    def test_negative_audit_tamper_detected(self):
        self.ingest()
        text = self.core.audit_path.read_text()
        self.core.audit_path.write_text(text.replace('"event":"Ingest"', '"event":"Reject"', 1))
        with self.assertRaises(IntegrityError):
            self.core.verify_chain()

    def test_negative_propose_direct_vault_rejected(self):
        self.ingest()
        before = (self.root / "vault/doc-001/v1/raw").read_bytes()
        with self.assertRaises(AccessDenied):
            self.core.propose_update("doc-001", "bad.txt", "x", "vault/doc-001/v1/raw")
        self.assertEqual((self.root / "vault/doc-001/v1/raw").read_bytes(), before)

    def test_exporter_creates_manifest_and_source(self):
        self.ingest()
        output = self.root / "bundle"
        result = export_bundle(self.root, ["doc-001"], output)
        self.assertEqual(len(result["files"]), 1)
        self.assertTrue((output / "manifest.json").is_file())
        self.assertEqual((output / "files/doc-001/v1/raw").read_bytes(), b"alpha\nbeta\ngamma\n")


class RESTAuthTests(unittest.TestCase):
    def setUp(self):
        self.original_root = api_core.root
        self.original_token = api_core.api_token
        self.temp = tempfile.TemporaryDirectory()
        import api
        api.core = UserSideCore(self.temp.name, "right-token")
        self.client = TestClient(app)

    def tearDown(self):
        import api
        api.core = api_core
        self.temp.cleanup()

    def test_missing_and_wrong_token_rejected(self):
        self.assertEqual(self.client.get("/tools/list_registry").status_code, 401)
        self.assertEqual(self.client.get("/tools/list_registry", headers={"Authorization": "Bearer wrong"}).status_code, 401)
        self.assertEqual(self.client.get("/tools/list_registry", headers={"Authorization": "Bearer right-token"}).status_code, 200)

    def test_remote_mcp_auth_middleware(self):
        import asyncio
        from mcp_server import BearerAuthASGIMiddleware

        async def endpoint(scope, receive, send):
            await send({"type": "http.response.start", "status": 204, "headers": []})
            await send({"type": "http.response.body", "body": b""})

        async def request(headers):
            sent = []
            async def receive():
                return {"type": "http.request", "body": b"", "more_body": False}
            async def send(message):
                sent.append(message)
            await BearerAuthASGIMiddleware(endpoint, "right-token")(
                {"type": "http", "headers": headers}, receive, send
            )
            return sent[0]["status"]

        self.assertEqual(asyncio.run(request([])), 401)
        self.assertEqual(asyncio.run(request([(b"authorization", b"Bearer wrong")])), 401)
        self.assertEqual(asyncio.run(request([(b"authorization", b"Bearer right-token")])), 204)


if __name__ == "__main__":
    unittest.main(verbosity=2)
