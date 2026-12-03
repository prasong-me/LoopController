# CORE_PROTOCOL.md — User-Side Core System

## Authority and source integrity
- `vault/` is the immutable source store. Original source bytes must not be overwritten or deleted by AI tools.
- The platform AI Memory Summary is not a substitute for original files in `registry.db` and `vault/`.
- Proposed changes must be written only to `pending/` and carry status `DECLARED`.
- A direct write attempt targeting `vault/` must be rejected and audited.

## Required retrieval sequence
1. Call `list_registry` before answering from this system.
2. Select the exact `file_id` and `version` from registry metadata.
3. Call `read_exact` for the complete raw source or `read_range` for a bounded line range.
4. The runtime verifies SHA-256 against `registry.db` before returning source bytes.
5. If the registry, file, or hash cannot be verified, fail closed and do not substitute a summary.

## Fidelity
- Do not summarize in place of enumerating source material when exact source content is requested.
- Do not truncate, paraphrase, silently normalize, or alter the meaning of original source content.
- Preserve the complete bytes in `vault/`; use `pending/` for proposals.

## Status and delivery distinctions
- `OBSERVED`: directly inspected by the runtime.
- `DECLARED`: user- or AI-proposed content not independently verified as source truth.
- `UNKNOWN`: not established by available evidence.
- `BLOCKED`: operation cannot proceed because of missing permissions, files, or integrity evidence.
- `Recorded`, `Verified`, and `Delivered` are separate events and must not be treated as synonyms.
- Each response based on this registry must label the relevant status explicitly.

## Audit
- `audit.jsonl` is append-only at the application layer and hash chained from `GENESIS_HASH = "0" * 64`.
- Ingest, Read, Verify, Propose, and Reject events are appended to the ledger.
- Use `verify_chain()` to check sequence, predecessor hashes, and each entry hash.
