# Native CLI execution candidate

The Native CLI backend is selectable for dry runs. The live gate is closed in this release. Authorizing a run in the dashboard or passing `--execute` does not activate this backend.

## Policy native-cli-v1

- Antigravity receives a fresh disposable snapshot of the owner-authorized source. It uses the existing `accept-edits --sandbox` adapter with session settings requesting sandbox-only automatic execution and denying named external tool actions. The backend adds no command allow rules and passes no bypass flag. A noninteractive run that emits diagnostics on stderr does not have its edits imported. Stored provider settings, effective tool permissions, and silent denials still need verification on the real CLI.
- Codex plans, reviews, and assesses from an empty disposable source directory. It receives structured task context on stdin and a local copy of the output schema. The adapter requests read-only mode, explicit Windows MXC, approval policy `never`, and disabled user config and plugins. The option allowing an empty non-Git directory leaves the requested sandbox in place. Installed restrictions still need verification. Earlier probes found that `unified_exec` stayed enabled despite a disable flag.
- The existing controller reserves and journals each provider call. A successful structured Antigravity reply and clean cancellation state are required before the host validates and imports changes. The host owns the original repository, worktree, controller policy, authoritative records, canonical diff, and checkpoint. Snapshot imports remain subject to the existing path, size, manifest, and task-scope checks.
- Verification reuses the existing credential-free Windows AppContainer verifier. It stages AgentBridge's Python, keeps its source snapshot read-only, and runs without Internet capabilities. Unsupported verifier commands block the task. The backend uses existing subprocess cancellation for the providers. Cancellation, timeout, or an invalid reply leaves the disposable edits outside the host worktree. Detached Windows descendants can survive the existing process-tree cancellation, so actual cleanup is an activation prerequisite.
- Every authorized session records its backend and policy version with its existing owner policy. Resume rejects a different binding. Changes to native flags or execution rules require a new policy version and a new authorization. Neither backend falls back to the other.

## Security boundaries

A disposable directory and host-side validation control what gets imported. They do not enforce OS-level read or write restrictions outside that directory. The native providers themselves launch under the desktop account and use their supported desktop subscription sign-in. Other files and provider credential state accessible to that account remain at risk if a direct tool or shell command escapes its configured boundary. Dedicated scratch paths and filtered environment variables do not remove that access.

Desktop Codex MXC denied synthetic credential reads, writes, and a TCP connection for its tested shell command and child under a custom policy. That result does not establish protection for the Codex process, all direct tools, or this candidate's exact invocation. Antigravity discovered a restricted agent and initialized ACP offline. Those results did not exercise its direct file or shell tools. The requested terminal restrictions do not establish a global egress policy for provider service calls or other tools. The backend accepts bounded provider output after the existing process runner has buffered it. [Provider boundary evidence](ISOLATION.md#actual-offline-evidence)

Before activation, verify these exact CLI modes, credential and filesystem access, external tool behavior, network egress, and process cleanup. Obtain separate owner acceptance of the demonstrated policy and remaining desktop risks. This release intentionally has no activation switch.

## Start and preview

Run these from the AgentBridge checkout when setup or a frontend rebuild is needed.

```powershell
.\setup-web.ps1
.\start-web.ps1
```

Open `http://127.0.0.1:8765`, sign in, choose **Workspace → AUTONOMOUS**, and select **Native CLI candidate** under **Execution**. Use the existing [disposable project instructions](README.md#preview-against-a-disposable-repository) and select **Dry run**. The same selection is available as `--execution-backend native-cli` on the autonomous CLI dry-run command. **Restricted AppContainer** remains the default.

## Proposed first live session

Once the policy has been verified and separately accepted, use a fresh disposable repository with no sensitive data. Authorize only a small source file and the specific local Python verifier file, with an observable acceptance criterion. Choose one task, one cycle, and a four-invocation allowance covering Manager plan, Antigravity implementation, Codex review, and final assessment. Review the dry-run baseline and authorize that allowance before starting. A required permission escalation or revision beyond the allowance stops the run. Review local checkpoints before accepting any changes.
