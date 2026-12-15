import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROTOCOL = ROOT / "work_protocol.py"
RESUME = ROOT / "WORK_RESUME.json"


class WorkProtocolTests(unittest.TestCase):
    def test_resume_record_has_required_fields(self):
        state = json.loads(RESUME.read_text(encoding="utf-8"))
        required = {
            "schema_version", "task_id", "objective", "status", "started_at",
            "updated_at", "baseline_commit", "changed_files", "tests", "evidence",
            "blockers", "next_steps",
        }
        self.assertTrue(required.issubset(state))
        self.assertTrue(state["task_id"])
        self.assertTrue(state["objective"])
        self.assertTrue(state["next_steps"])

    def test_preflight_command_runs_successfully(self):
        result = subprocess.run(
            [sys.executable, str(PROTOCOL), "preflight"],
            cwd=ROOT, text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("PRE-FLIGHT OK", result.stdout)

    def test_agent_instructions_require_read_and_test(self):
        instructions = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("Read this file and `WORK_RESUME.json`", instructions)
        self.assertIn("No proof, no completion claim.", instructions)
        self.assertIn("record-test", instructions)


if __files__ == "__main__":
    unittest.main()
