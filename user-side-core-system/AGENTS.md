# Mandatory Work Protocol

This repository uses a mandatory resume-and-verification workflow. These instructions apply before every task and every continuation.

## Before changing anything
1. Read this file and `WORK_RESUME.json`.
2. Read the latest relevant source, tests, CI workflow, and prior evidence. Never rely on a summary when the underlying source can be fetched.
3. Run `python work_protocol.py preflight`. Do not edit files if preflight fails; repair the resume record first.
4. Identify the exact task, scope, baseline commit, existing behavior, and files expected to change.

## While working
1. Update `WORK_RESUME.json` when scope, files, findings, or next steps change.
2. Record each changed file and its resulting commit/blob SHA when available.
3. Do not overwrite unrelated work or reintroduce stale backup payloads.

## After creating or changing anything
1. Invoke the changed component or run its targeted test. A file existing is not proof that the feature works.
2. Run the full project test suite when practical.
3. Record each exact command, exit code, and concise result in `WORK_RESUME.json` using `python work_protocol.py record-test --name NAME -- COMMAND [ARGS...]`.
4. Verify CI/deployment from the provider's actual status before claiming success. A local test is not CI proof; a CI pass is not deployment proof.
5. If a test fails, preserve the failure evidence, fix the cause, and rerun the relevant test.

## Handoff
Before stopping, update `WORK_RESUME.json` with status, verified evidence, blockers, and a concrete next step. Never mark a task complete while required tests or external verification remain outstanding.

## Non-negotiable
- No proof, no completion claim.
- Never invent test results, SHAs, deployment state, or credentials.
- Do not touch unrelated IRIS resources.
