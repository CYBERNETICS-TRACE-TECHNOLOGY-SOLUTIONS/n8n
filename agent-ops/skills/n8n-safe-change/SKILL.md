---
name: n8n-safe-change
description: Change, deploy or roll back an n8n workflow on a live instance without breaking production. Use before any create, update, activate, deactivate, autofix or delete on an n8n instance, and when promoting a workflow from staging to production.
compatibility: Needs the n8n-mcp server connected with an API key that can write to the target instance. A staging instance is required for anything that touches a production workflow.
---

# Safe change to an n8n workflow

One path for every write: validate, change staging, test, then promote. Skipping a step
is a decision the user makes, not you.

## Gate 0: know the target

1. Call `n8n_health_check`. State the instance URL and whether it is staging or
   production. If you cannot tell which it is, ask.
2. If several instances are configured, name the instance on every call.
3. Read the schemas of the tools you are about to use (`tools_documentation` or the
   tool list). Do not rely on parameter names from memory or from this file.
4. One editor at a time. If someone else may be editing the workflow, stop and ask:
   the API has no conditional write, so the last save wins silently.

## Gate 1: record the starting point

- Fetch the current workflow with `n8n_get_workflow` and keep it.
- Confirm a version exists to return to with `n8n_workflow_versions`. If version
  history is unavailable on this instance, save the fetched JSON to a file and tell
  the user that file is the rollback.

## Gate 2: change staging first

- Apply the change to the staging copy. Prefer `n8n_update_partial_workflow` (small,
  reviewable operations) over `n8n_update_full_workflow`.
- Run `n8n_validate_workflow`. Fix errors. `n8n_autofix_workflow` may be used on
  staging only, in preview mode first, and you report exactly what it changed.
- Re-fetch the workflow and check the `connections` object by eye: every node the
  change touched is still wired where it should be.

## Gate 3: test

- Run `n8n_test_workflow` on staging with input that exercises the changed path, and
  read the result with `n8n_executions`. A passing validation is not a test.
- If the workflow cannot be test-executed (trigger type, missing staging credentials),
  say so. That is a reason to ask the user, not to skip ahead.

## Gate 4: promote

Production writes need the user's explicit go-ahead for this specific change, in this
conversation. A general earlier approval does not count.

1. Show the diff: nodes added, removed, changed; connections changed.
2. After approval, apply the same operations to production.
3. Validate, re-fetch, and check `connections` again.
4. Watch the next executions with `n8n_executions`. If the first run fails, roll back.

## Rollback

Restore the previous version with `n8n_workflow_versions`, or re-apply the JSON saved
at Gate 1. Then confirm with a re-fetch. Report that a rollback happened and why.

## Never

- Never call `n8n_delete_workflow` or delete credentials, variables or data table rows
  without the user naming the exact item and confirming.
- Never put a token, password or key in a node parameter. Use `n8n_manage_credentials`
  or have the user create the credential.
- Never run autofix against production.
- Never report "deployed" without the re-fetch and the first execution result.
