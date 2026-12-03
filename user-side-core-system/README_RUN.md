# User-Side Core System

## Layout
- `vault/{file_id}/v{n}/raw`: immutable source bytes.
- `pending/`: AI proposals and their JSON metadata.
- `registry.db`: SQLite registry (`files`, exactly nine required metadata fields).
- `audit.jsonl`: append-only hash-chained event ledger.
- `core.py`: shared runtime implementation.
- `api.py`: authenticated REST API.
- `mcp_server.py`: MCP stdio, Streamable HTTP, and SSE transports.
- `portable_bundle_exporter.py`: verified offline bundle export.
- `openapi.yaml`: REST contract.
- `tests/`: automated positive and negative tests.

Each stored version is one `files` record, keyed by the composite primary key `(file_id, version)`. `file_id` remains stable across versions. `parent_version_id` records the preceding version as `<file_id>:v<version>`; version 1 has a null parent. A later version is accepted only when its immediate parent record exists.

## Install
Python 3.11+ is recommended.

```sh
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
```

## Initialize and ingest
```sh
export USER_SIDE_CORE_ROOT="$PWD"
python - <<'PY'
from core import UserSideCore
core = UserSideCore(".")
core.ingest("SPEC-001", "spec.md", "# Source\\nOriginal content\\n", "spec")
print(core.list_registry())
print(core.verify_chain())
PY
```

Keep the same `file_id` for each version of one source. For a later version, increment `version` and set `parent_version_id` to `<file_id>:v<previous-version>`.

## REST API
Set a strong token before starting the API. Requests without a valid Bearer token fail closed.

```sh
export USER_SIDE_CORE_TOKEN='replace-with-a-long-random-secret'
export USER_SIDE_CORE_ROOT="$PWD"
uvicorn api:app --host 127.0.0.1 --port 8000
```

Example:
```sh
curl -H "Authorization: Bearer $USER_SIDE_CORE_TOKEN" http://127.0.0.1:8000/tools/list_registry
```

## MCP transports
```sh
# Local desktop / CLI / IDE (stdio)
python mcp_server.py --transport stdio

# Remote Streamable HTTP (authenticated)
USER_SIDE_CORE_TOKEN="$USER_SIDE_CORE_TOKEN" python mcp_server.py --transport streamable-http --host 127.0.0.1 --port 8001

# Remote SSE (authenticated; requires MCP SDK SSE support)
USER_SIDE_CORE_TOKEN="$USER_SIDE_CORE_TOKEN" python mcp_server.py --transport sse --host 127.0.0.1 --port 8001
```

Remote MCP ASGI requests are protected by BearerAuthASGIMiddleware. Do not expose the service to an untrusted network without TLS and network-level controls. stdio is a local process transport and does not expose an HTTP listener.

## Export selected source files
```sh
python portable_bundle_exporter.py --file-id SPEC-001 --output ./portable-export
```
The destination must not already exist. The exporter verifies every source hash before copying bytes and writes `manifest.json`.

## Tests
```sh
python -m unittest discover -s tests -v
```

## Status semantics
`OBSERVED`, `DECLARED`, `UNKNOWN`, and `BLOCKED` are evidence labels. Registry `status` is constrained to `DECLARED`, `OBSERVED`, `VERIFIED`, or `BLOCKED` exactly as specified. `UNKNOWN` is a reporting status, not a persisted `files.status` value.
