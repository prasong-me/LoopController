from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from core import UserSideCore


class UserSideCoreMCPTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        os.environ["USER_SIDE_CORE_ROOT"] = str(self.root)
        os.environ["USER_SIDE_CORE_TOKEN"] = "mcp-test-secret"
        import importlib
        import api
        importlib.reload(api)
        self.api = api
        self.api.core.ingest("MCP-DOC", "sample.txt", "line1\\nline2\\nline3\\n", "user_original")
        self.client = TestClient(api.app)
        self.headers = {"Authorization": "Bearer mcp-test-secret"}

    def tearDown(self):
        self.client.close()
        self.temp.cleanup()
        os.environ.pop("USER_SIDE_CORE_ROOT", None)
        os.environ.pop("USER_SIDE_CORE_TOKEN", None)

    def test_mcp_requires_bearer_token(self):
        r1 = self.client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        self.assertEqual(r1.status_code, 401)
        r2 = self.client.get("/mcp")
        self.assertEqual(r2.status_code, 401)
        r3 = self.client.get("/mcp", headers=self.headers)
        self.assertEqual(r3.status_code, 405)

    def test_mcp_initialize_and_tools_list(self):
        init_res = self.client.post("/mcp", headers=self.headers, json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-03-26"},
        })
        self.assertEqual(init_res.status_code, 200)
        body = init_res.json()
        self.assertEqual(body["result"]["serverInfo"]["name"], "user-side-core-system")

        notif = self.client.post("/mcp", headers=self.headers, json={
            "jsonrpc": "2.0",
            "method": "notifications/initialized",
        })
        self.assertEqual(notif.status_code, 202)

        tools_res = self.client.post("/mcp", headers=self.headers, json={
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/list",
        })
        self.assertEqual(tools_res.status_code, 200)
        names = [t["name"] for t in tools_res.json()["result"]["tools"]]
        self.assertEqual(names, ["list_registry", "read_exact", "read_range", "verify_hash", "propose_update"])

    def test_mcp_five_tool_calls_and_vault_protection(self):
        def call_tool(req_id, name, arguments):
            res = self.client.post("/mcp", headers=self.headers, json={
                "jsonrpc": "2.0",
                "id": req_id,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            })
            self.assertEqual(res.status_code, 200)
            return res.json()["result"]

        reg = call_tool(10, "list_registry", {})
        self.assertFalse(reg["isError"])
        self.assertEqual(json.loads(reg["content"][0]["text"])[0]["file_id"], "MCP-DOC")

        exact = call_tool(11, "read_exact", {"file_id": "MCP-DOC", "version": 1})
        self.assertFalse(exact["isError"])
        self.assertEqual(exact["content"][0]["text"], "line1\\nline2\\nline3\\n")

        rng = call_tool(12, "read_range", {"file_id": "MCP-DOC", "version": 1, "line_start": 2, "line_end": 3})
        self.assertFalse(rng["isError"])
        self.assertEqual(json.loads(rng["content"][0]["text"])["content"], "line2\\nline3\\n")

        ver = call_tool(13, "verify_hash", {"file_id": "MCP-DOC", "version": 1})
        self.assertFalse(ver["isError"])
        self.assertTrue(json.loads(ver["content"][0]["text"])["valid"])

        prop = call_tool(14, "propose_update", {
            "file_id": "MCP-DOC",
            "filename": "draft.txt",
            "content": "proposed",
        })
        self.assertFalse(prop["isError"])
        self.assertEqual(json.loads(prop["content"][0]["text"])["status"], "DECLARED")

        bad = call_tool(15, "propose_update", {
            "file_id": "MCP-DOC",
            "filename": "bad.txt",
            "content": "overwrite",
            "target_path": "vault/MCP-DOC/v1/raw",
        })
        self.assertTrue(bad["isError"])

    def test_mcp_stdio_transport_without_external_sdk(self):
        project_dir = Path(__file__).resolve().parent.parent
        requests = "\\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "list_registry", "arguments": {}}}),
        ]) + "\\n"
        env = dict(os.environ)
        env["PYTHONPATH"] = str(project_dir)
        proc = subprocess.run(
            [sys.executable, "-S", str(project_dir / "mcp_server.py"), "--transport", "stdio", "--root", str(self.root)],
            input=requests,
            text=True,
            capture_output=True,
            env=env,
            check=True,
        )
        lines = [json.loads(line) for line in proc.stdout.strip().splitlines()]
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[0]["result"]["serverInfo"]["name"], "user-side-core-system")
        self.assertEqual(len(lines[1]["result"]["tools"]), 5)
        self.assertEqual(json.loads(lines[2]["result"]["content"][0]["text"])[0]["file_id"], "MCP-DOC")


if __name__ == "__main__":
    unittest.main(verbosity=2)
