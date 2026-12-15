"""Mandatory task resume and verification gate (Python standard library only)."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STATE_FILE = ROOT / "WORK_RESUME.json"
REQUIRED = (
    "schema_version", "task_id", "objective", "status", "started_at",
    "updated_at", "baseline_commit", "changed_files", "tests", "evidence",
    "blockers", "next_steps",
)


def now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def load_state() -> dict:
    if not STATE_FILE.is_file():
        raise ValueError("WORK_RESUME.json is missing")
    with STATE_FILE.open("r", encoding="utf-8") as handle:
        state = json.load(handle)
    if not isinstance(state, dict):
        raise ValueError("WORK_RESUME.json must contain a JSON object")
    missing = [key for key in REQUIRED if key not in state]
    if missing:
        raise ValueError("resume record missing fields: " + ", ".join(missing))
    for key in ("changed_files", "tests", "evidence", "blockers", "next_steps"):
        if not isinstance(state[key], list):
            raise ValueError(f"{key} must be a list")
    for key in ("task_id", "objective", "status", "started_at", "updated_at"):
        if not isinstance(state[key], str) or not state[key].strip():
            raise ValueError(f"{key} must be a non-empty string")
    if not state["next_steps"]:
        raise ValueError("next_steps must contain at least one actionable item")
    return state


def save_state(state: dict) -> None:
    state["updated_at"] = now()
    temporary = STATE_FILE.with_suffix(".json.tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(state, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    temporary.replace(STATE_FILE)


def preflight() -> int:
    try:
        state = load_state()
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"PRE-FLIGHT FAILED: {exc}", file=sys.stderr)
        return 2
    print(f"PRE-FLIGHT OK: {state['task_id']} [{state['status']}]")
    print(f"Objective: {state['objective']}")
    print(f"Baseline: {state['baseline_commit']}")
    print(f"Next step: {state['next_steps'][0]}")
    return 0


def record_test(name: str, command: list[str]) -> int:
    if not command:
        print("A command is required after --", file=sys.stderr)
        return 2
    try:
        state = load_state()
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"Cannot record test: {exc}", file=sys.stderr)
        return 2
    completed = subprocess.run(command, cwd=ROOT, text=True, capture_output=True)
    state["tests"].append({
        "name": name,
        "command": command,
        "exit_code": completed.returncode,
        "result": "passed" if completed.returncode == 0 else "failed",
        "recorded_at": now(),
        "stdout": completed.stdout[-4000:],
        "stderr": completed.stderr[-4000:],
    })
    save_state(state)
    print(f"{name}: {'PASS' if completed.returncode == 0 else 'FAIL'} (exit {completed.returncode})")
    if completed.stdout:
        print(completed.stdout.rstrip())
    if completed.stderr:
        print(completed.stderr.rstrip(), file=sys.stderr)
    return completed.returncode


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("preflight", help="Read and validate the latest resume record")
    test_parser = sub.add_parser("record-test", help="Run a test command and append its evidence")
    test_parser.add_argument("--name", required=True)
    test_parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if args.action == "preflight":
        return preflight()
    if args.action == "record-test":
        command = args.command[1:] if args.command[:1] == ["--"] else args.command
        return record_test(args.name, command)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
