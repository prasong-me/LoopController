from __future__ import annotations

import base64
import html
import io
import json
import os
import secrets
import stat
import tempfile
import zipfile
from pathlib import PurePosixPath
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi import Request, UploadFile, File, Form
from pydantic import BaseModel, Field

from core import AccessDenied, CoreError, UserSideCore
from mcp_protocol import handle_jsonrpc_message

ROOT = Path(os.environ.get("USER_SIDE_CORE_ROOT", Path(__file__).resolve().parent))
TOKEN = os.environ.get("USER_SIDE_CORE_TOKEN", "")
core = UserSideCore(ROOT, TOKEN or None)
app = FastAPI(title="User-Side Core System API", version="1.0.0")


class ProposeRequest(BaseModel):
    file_id: str
    filename: str
    content: str
    target_path: str | None = None
    source_type: str = "ai_proposal"
    metadata: dict[str, Any] = Field(default_factory=dict)


def authenticated(authorization: str | None = Header(default=None)) -> None:
    token = authorization[7:] if authorization and authorization.startswith("Bearer ") else None
    try:
        core.require_token(token)
    except AccessDenied as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc


def handle(call):
    try:
        return call()
    except AccessDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except CoreError as exc:
        raise HTTPException(status_code=409 if "mismatch" in str(exc) or "missing" in str(exc) else 404, detail=str(exc)) from exc
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/health")
def health(_: None = Depends(authenticated)):
    return {"status": "OBSERVED", "service": "user-side-core-system", "mcp_embedded": True, "mcp_endpoint": "/mcp"}


@app.get("/tools/list_registry")
def list_registry(_: None = Depends(authenticated)):
    return handle(core.list_registry)


@app.get("/tools/read_exact/{file_id}/{version}")
def read_exact(file_id: str, version: int, _: None = Depends(authenticated)):
    data = handle(lambda: core.read_exact(file_id, version))
    return Response(content=data, media_type="application/octet-stream")


@app.get("/tools/read_range/{file_id}/{version}")
def read_range(file_id: str, version: int, line_start: int, line_end: int, _: None = Depends(authenticated)):
    return handle(lambda: core.read_range(file_id, version, line_start, line_end))


@app.post("/tools/verify_hash/{file_id}/{version}")
def verify_hash(file_id: str, version: int, _: None = Depends(authenticated)):
    return handle(lambda: core.verify_hash(file_id, version))


@app.post("/tools/propose_update")
def propose_update(request: ProposeRequest, _: None = Depends(authenticated)):
    return handle(lambda: core.propose_update(
        request.file_id, request.filename, request.content, request.target_path,
        request.source_type, request.metadata
    ))

# Additive iPhone UI. The immutable core and the five existing tool routes above
# remain unchanged. Browser authentication accepts Bearer auth, or HTTP Basic
# with USER_SIDE_CORE_TOKEN as the password (username is ignored).
def authenticated_ui(request: Request) -> None:
    supplied = None
    authorization = request.headers.get("authorization", "")
    if authorization.startswith("Bearer "):
        supplied = authorization[7:]
    elif authorization.startswith("Basic "):
        try:
            decoded = base64.b64decode(authorization[6:], validate=True).decode("utf-8")
            _, separator, password = decoded.partition(":")
            if separator:
                supplied = password
        except (ValueError, UnicodeDecodeError):
            supplied = None
    try:
        core.require_token(supplied)
    except AccessDenied as exc:
        raise HTTPException(
            status_code=401,
            detail="USER_SIDE_CORE_TOKEN is required",
            headers={"WWW-Authenticate": 'Basic realm="User-Side Core", charset="UTF-8"'},
        ) from exc


def _ui_page(message: str = "") -> str:
    registry = handle(core.list_registry)
    pending_items = []
    for manifest_path in sorted(core.pending.glob("*/proposal.json")):
        try:
            proposal = json.loads(manifest_path.read_text(encoding="utf-8"))
            pending_items.append((manifest_path.parent, proposal))
        except (OSError, json.JSONDecodeError):
            pending_items.append((manifest_path.parent, {"proposal_id": manifest_path.parent.name, "status": "BLOCKED", "filename": "Unreadable proposal manifest"}))
    registry_rows = "".join(
        "<tr>" + "".join(f"<td>{html.escape(str(record[field] if record[field] is not None else ''))}</td>" for field in
        ("file_id", "filename", "version", "status", "sha256", "path")) + "</tr>"
        for record in registry
    ) or '<tr><td colspan="6">No registry records</td></tr>'
    pending_cards = []
    for folder, proposal in pending_items:
        proposal_id = html.escape(str(proposal.get("proposal_id", folder.name)))
        status = html.escape(str(proposal.get("status", "UNKNOWN")))
        filename = html.escape(str(proposal.get("filename", "")))
        file_id = html.escape(str(proposal.get("file_id", "")))
        pending_cards.append(
            f'<article><strong>{filename}</strong><p>{file_id} · {status}</p>'
            f'<form method="post" action="/ui/approve">'
            f'<input type="hidden" name="proposal_id" value="{proposal_id}">'
            f'<button type="submit">Approve into vault</button></form></article>'
        )
    pending_html = "".join(pending_cards) or "<p>No pending proposals</p>"
    notice = f'<p class="notice">{html.escape(message)}</p>' if message else ""
    audit_status = handle(core.verify_chain)
    audit_text = core.audit_path.read_text(encoding="utf-8")
    return f'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#111827"><title>User-Side Core</title>
<style>
:root{{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;color:#172033;background:#f3f5f8}}
body{{margin:0;padding:18px;max-width:980px;margin-inline:auto}}h1{{font-size:25px}}h2{{font-size:19px;margin-top:28px}}
section{{background:white;border:1px solid #dce2ea;border-radius:14px;padding:16px;margin:14px 0;overflow-wrap:anywhere}}
input,button,textarea{{font:inherit;width:100%;box-sizing:border-box;padding:12px;margin:7px 0;border:1px solid #b9c3d0;border-radius:9px}}
button{{background:#172033;color:white;border:0;font-weight:600}}table{{width:100%;border-collapse:collapse;font-size:12px}}td,th{{padding:8px;border-bottom:1px solid #e3e7ed;text-align:left;overflow-wrap:anywhere}}
.table-wrap{{overflow-x:auto}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;font-size:11px;max-height:320px;overflow:auto;background:#f5f6f8;padding:10px;border-radius:8px}}
.notice{{padding:10px;background:#e8f5e9;border-radius:8px}}article{{border:1px solid #e3e7ed;padding:10px;border-radius:9px;margin:8px 0}}
</style></head><body><h1>User-Side Core System</h1>{notice}
<section><h2>Upload immutable source into vault/</h2><form method="post" action="/ui/upload" enctype="multipart/form-data">
<label>File ID</label><input name="file_id" required pattern="[A-Za-z0-9._-]+">
<label>Source type</label><input name="source_type" value="user_original" required>
<label>Version</label><input name="version" type="number" min="1" value="1" required>
<label>Parent version ID (required for versions after 1)</label><input name="parent_version_id">
<label>File</label><input name="upload" type="file" required><button type="submit">Upload to vault</button></form></section>
<section><h2>Registry ({len(registry)})</h2><div class="table-wrap"><table><thead><tr><th>File ID</th><th>Filename</th><th>Version</th><th>Status</th><th>SHA-256</th><th>Path</th></tr></thead><tbody>{registry_rows}</tbody></table></div></section>
<section><h2>Pending proposals ({len(pending_items)})</h2>{pending_html}</section>
<section><h2>Portable Bundle</h2><form method="post" action="/ui/bundle"><label>File IDs (one per line)</label><textarea name="file_ids" rows="4" placeholder="SPEC-001" required></textarea><button type="submit">Download verified Portable Bundle (.zip)</button></form></section>
<section><h2>Restore Full Backup</h2><form method="post" action="/ui/restore" enctype="multipart/form-data"><label>Verified full-system backup (.zip)</label><input name="backup" type="file" accept=".zip,application/zip" required><button type="submit">Validate and restore into a separate candidate directory</button></form><p>Restore never overwrites the active vault. Review the candidate before switching USER_SIDE_CORE_ROOT.</p></section>
<section><h2>Audit Ledger</h2><p>Chain valid: {str(audit_status['valid']).lower()} · Records: {audit_status['records']}</p><pre>{html.escape(audit_text)}</pre></section>
</body></html>'''


@app.get("/ui", response_class=HTMLResponse)
def ui_home(_: None = Depends(authenticated_ui)):
    return HTMLResponse(_ui_page())


@app.post("/ui/upload", response_class=HTMLResponse)
async def ui_upload(
    file_id: str = Form(...), source_type: str = Form("user_original"),
    version: int = Form(1), parent_version_id: str | None = Form(None),
    upload: UploadFile = File(...), _: None = Depends(authenticated_ui),
):
    content = await upload.read()
    if len(content) > 10 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Maximum upload size is 10 MiB")
    try:
        record = core.ingest(file_id, Path(upload.filename or "upload.bin").name, content,
                             source_type, "OBSERVED", version, parent_version_id or None)
    except (CoreError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return HTMLResponse(_ui_page(f"Uploaded and recorded: {record['file_id']} v{record['version']}"))


@app.post("/ui/approve", response_class=HTMLResponse)
def ui_approve(proposal_id: str = Form(...), _: None = Depends(authenticated_ui)):
    if not proposal_id or Path(proposal_id).name != proposal_id:
        raise HTTPException(status_code=400, detail="Invalid proposal_id")
    folder = (core.pending / proposal_id).resolve()
    if core.pending.resolve() not in folder.parents:
        raise HTTPException(status_code=400, detail="Invalid proposal path")
    manifest_path = folder / "proposal.json"
    try:
        proposal = json.loads(manifest_path.read_text(encoding="utf-8"))
        raw_path = (folder / Path(proposal["filename"]).name).resolve()
        if folder not in raw_path.parents or not raw_path.is_file():
            raise ValueError("Proposal source is missing or invalid")
        content = raw_path.read_bytes()
        import hashlib
        if hashlib.sha256(content).hexdigest() != proposal["sha256"]:
            raise ValueError("Proposal SHA-256 mismatch; approval blocked")
        existing = [r for r in core.list_registry() if r["file_id"] == proposal["file_id"]]
        next_version = max((r["version"] for r in existing), default=0) + 1
        parent_id = f"{proposal['file_id']}:v{next_version - 1}" if next_version > 1 else None
        record = core.ingest(proposal["file_id"], proposal["filename"], content,
                             "approved_proposal", "OBSERVED", next_version, parent_id)
    except (OSError, KeyError, ValueError, CoreError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=409, detail=f"Approval blocked: {exc}") from exc
    return HTMLResponse(_ui_page(f"Approved into vault: {record['file_id']} v{record['version']}. Pending evidence retained."))


@app.post("/ui/bundle")
def ui_bundle(file_ids: str = Form(...), _: None = Depends(authenticated_ui)):
    from portable_bundle_exporter import export_bundle
    selected = [item.strip() for item in file_ids.splitlines() if item.strip()]
    if not selected:
        raise HTTPException(status_code=400, detail="At least one file_id is required")
    with tempfile.TemporaryDirectory(prefix="user-side-core-bundle-") as temporary:
        bundle_dir = Path(temporary) / "portable-bundle"
        try:
            export_bundle(ROOT, selected, bundle_dir)
        except (ValueError, CoreError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        archive_path = Path(temporary) / "portable-bundle.zip"
        with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(bundle_dir.rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(bundle_dir).as_posix())
        payload = archive_path.read_bytes()
    return Response(payload, media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="user-side-core-portable-bundle.zip"'})


@app.post("/ui/backup")
def ui_backup(_: None = Depends(authenticated_ui)):
    from full_backup_exporter import export_full_backup
    with tempfile.TemporaryDirectory() as tmp:
        backup_dir = Path(tmp) / "full-system-backup"
        export_full_backup(ROOT, backup_dir)
        zip_path = Path(tmp) / "full-system-backup.zip"
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for item in sorted(backup_dir.rglob("*")):
                if item.is_file():
                    zf.write(item, Path("full-system-backup") / item.relative_to(backup_dir))
        return Response(
            content=zip_path.read_bytes(),
            media_type="application/zip",
            headers={"Content-Disposition": "attachment; filename=full-system-backup.zip"},
        )

@app.post("/ui/restore", response_class=HTMLResponse)
async def ui_restore(backup: UploadFile = File(...), _: None = Depends(authenticated_ui)):
    # Bound both compressed upload size and total expanded size to limit archive abuse.
    payload = await backup.read(512 * 1024 * 1024 + 1)
    if len(payload) > 512 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Maximum backup upload size is 512 MiB")
    from restore_full_backup import RestoreError, restore_full_backup

    with tempfile.TemporaryDirectory(prefix="user-side-core-restore-upload-") as temporary:
        extract_root = Path(temporary).resolve()
        try:
            with zipfile.ZipFile(io.BytesIO(payload)) as archive:
                infos = archive.infolist()
                if len(infos) > 10000:
                    raise ValueError("Backup archive contains too many entries")
                expanded_size = 0
                manifest_dirs = set()
                for info in infos:
                    raw_name = info.filename
                    if "\\" in raw_name:
                        raise ValueError("Backup archive contains a non-portable path")
                    relative = PurePosixPath(raw_name)
                    if relative.is_absolute() or any(part in ("", ".", "..") for part in relative.parts):
                        raise ValueError("Backup archive contains an unsafe path")
                    mode = info.external_attr >> 16
                    if stat.S_ISLNK(mode):
                        raise ValueError("Backup archive contains a symbolic link")
                    if info.is_dir():
                        continue
                    expanded_size += info.file_size
                    if expanded_size > 512 * 1024 * 1024:
                        raise ValueError("Expanded backup exceeds 512 MiB")
                    target = (extract_root / Path(*relative.parts)).resolve()
                    target.relative_to(extract_root)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(info, "r") as source, target.open("xb") as destination:
                        while True:
                            chunk = source.read(1024 * 1024)
                            if not chunk:
                                break
                            destination.write(chunk)
                    if relative.name == "backup-manifest.json":
                        manifest_dirs.add(target.parent)
                if len(manifest_dirs) != 1:
                    raise ValueError("Archive must contain exactly one backup-manifest.json")
                backup_root = next(iter(manifest_dirs))
                # ZIP archives commonly omit empty directories; restore requires both roots.
                (backup_root / "vault").mkdir(exist_ok=True)
                (backup_root / "pending").mkdir(exist_ok=True)
                candidate_parent = ROOT / "restore-candidates"
                candidate_parent.mkdir(parents=True, exist_ok=True)
                destination = candidate_parent / secrets.token_hex(12)
                result = restore_full_backup(backup_root, destination)
        except (zipfile.BadZipFile, OSError, ValueError, RestoreError, FileExistsError) as exc:
            raise HTTPException(status_code=400, detail=f"Restore rejected: {exc}") from exc

    return HTMLResponse(_ui_page(
        f"Backup validated and restored to candidate directory: {result['destination']}. "
        "The active vault was not modified."
    ))


# Embedded MCP Streamable HTTP endpoint (same port as backend API)
@app.post("/mcp")
async def mcp_streamable_http(request: Request, _: None = Depends(authenticated)):
    try:
        payload = await request.json()
    except Exception:
        return JSONResponse(
            content={"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}},
            status_code=400,
        )
    result = handle_jsonrpc_message(core, payload)
    if result is None:
        return Response(status_code=202)
    return JSONResponse(content=result, status_code=200)


@app.get("/mcp")
def mcp_get_not_allowed(_: None = Depends(authenticated)):
    return Response(status_code=405, headers={"Allow": "POST"})
