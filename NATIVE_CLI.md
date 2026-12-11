# Native CLI execution candidate

The Native CLI backend is selectable for dry runs. The live gate is closed in this release. Authorizing a run in the dashboard or passing `--execute` does not activate this backend.

## Policy native-cli-v1

- Antigravity receives a fresh disposable snapshot of the owner-authorized source. It uses the existing `accept-edits --sandbox` adapter with session settings requesting sandbox-only automatic execution and denying named external tool actions. The backend adds no command allow rules and passes no bypass flag. A noninteractive run that emits diagnostics on stderr does not have its edits imported. Stored provider settings, effective tool permissions, and silent denials still need verification on the real CLI.
- Codex plans, reviews, and assesses from an empty disposable source directory. It receives structured task context on stdin and a local copy of the output schema. The adapter requests read-only mode, explicit Windows MXC, approval policy `never`, and disabled user config and plugins. The option allowing an empty non-Git directory leaves the requested sandbox in place. Installed restrictions still need verification. Earlier probes found that `unified_exec` stayed enabled despite a disable flag.
- The existing controller reserves and journals each provider call. A successful structured Antigravity reply and clean cancellation state are required before the host validates and imports changes. The host owns the original repository, worktree, controller policy, authoritative records, canonical diff, and checkpoint. Snapshot imports remain subject to the existing path, size, manifest, and task-scope checks.
- Verification reuses the existing credential-free Windows AppContainer verifier. It stages AgentBridge's Python, keeps its source snapshot read-only, and runs without Internet capabilities. Unsupported verifier commands block the task. The native transport caps stdout and stderr at 2 MiB each during collection, including catalog lookups. An overrun stops the launch and discards output before parsing. Cancellation, timeout, or an invalid reply leaves the disposable edits outside the host worktree. Whether the launch's descendants have stopped depends on Windows process-tree cleanup.
- Every authorized session records its backend and policy version with its existing owner policy. Resume rejects a different binding. Changes to native flags or execution rules require a new policy version and a new authorization. Neither backend falls back to the other.

## Security boundaries

A disposable directory and host-side validation control what gets imported. They do not enforce OS-level read or write restrictions outside that directory. The native providers themselves launch under the desktop account and use their supported desktop subscription sign-in. Other files and provider credential state accessible to that account remain at risk if a direct tool or shell command escapes its configured boundary. Dedicated scratch paths and filtered environment variables do not remove that access.

The installed read-only Codex sandbox permitted synthetic credential reads in the shell and its child. A detached grandchild survived both timeout and cancellation in the local transport probe. These results block `native-cli-v1` for live use. The earlier Codex probe denied credential reads under a custom policy with an explicit deny rule. The candidate does not select that policy. Antigravity tool containment and provider-wide outbound networking remain unverified. [Earlier provider boundary evidence](ISOLATION.md#actual-offline-evidence)

## Offline acceptance results

Tested on Windows 11 26H2 build 26300.9974 with Codex CLI 0.175.0 and Antigravity CLI 1.5.27. The CLI probes used disposable profile directories containing synthetic markers. They made zero model requests and zero real credential checks.

| Check | Result |
| --- | --- |
| Production command arguments | Both installed binaries returned exit 0 and usage when the arguments constructed by `NativeCLIBackend` were passed with `--help`. The Codex output schema was staged. Help establishes the installed options and command shape. It leaves authenticated startup, flag precedence and effective tool restrictions unverified. |
| Codex shell and ordinary child | The installed `codex sandbox` helper ran the existing synthetic fixture with explicit Windows MXC, approval policy `never`, and the built-in `:read-only` profile. Parent and child reported low-integrity AppContainer tokens with the same package SID. Both read the workspace file and the synthetic marker under `CODEX_HOME`. Both received `EACCES` for workspace, marker and outside-directory writes. The marker stayed intact. Repeating the read through the helper with `sandbox_mode="read-only"` also succeeded. Effective tool dispatch under `codex exec` remains unverified. |
| Codex shell egress | Both shell processes received Winsock `10013` for a TCP connection to the numeric test address. The hostname lookup returned `11001`. These results cover the tested shell path. The CLI's provider connection and other tools were outside the test. |
| Antigravity offline diagnostic | `agy acp --sandbox` initialized. The handshake also completed with the candidate's session arguments before `acp`. The ACP subcommand rejected those arguments when placed after `acp`. No direct file tool or shell command ran. The handshake cannot establish whether those settings take effect in ACP or what the production `accept-edits --sandbox` mode enforces. Google's current Windows terminal documentation also describes a mode in which folders outside the user profile stay readable. |
| Timeout and cancellation | Each fixture created a child using `DETACHED_PROCESS` and `CREATE_NEW_PROCESS_GROUP`. The direct child with a live parent wrote a start marker. Its survival marker stayed absent after either interruption. For each interruption, the detached grandchild whose intermediate parent had already exited wrote its start marker before interruption and its survival marker after the runner returned. The root process exited in all four cases. Provider-native cleanup for model-launched descendants remains unverified. |
| Output collection | Real Python fixtures delivered stdin and filled both streams to exactly the configured test limit. One byte over on either stream caused termination and empty returned output. An oversized reply after a disposable edit left the host worktree unchanged. When an exited process's descendant held the inherited pipes open, the runner returned at its one-second timeout and discarded the partial reply. |
| Full fixture workflow | The two-task Native CLI fixture ran through bounded local subprocesses with the real structured adapters, snapshot validation, AppContainer verification and local checkpoints. A pause after the first checkpoint left three of six invocations. A mismatched backend was rejected. Recovery with Native CLI reused the checkpoint, completed the dependent task and finished with zero remaining calls. The source repository head stayed unchanged. |

[Codex CLI command reference](https://learn.chatgpt.com/docs/cli/reference) · [Codex Windows sandbox](https://learn.chatgpt.com/docs/windows/windows-sandbox) · [Antigravity terminal sandbox](https://antigravity.google/docs/sandbox/?tab=cli) · [ACP tool calls](https://agentclientprotocol.com/protocol/v1/tool-calls)

The complete offline regression suite passed all 76 Python tests. All four frontend tests, TypeScript checking and the production frontend build passed.

## Remaining diagnostic decisions

The offline failures already block this policy. A successful live turn cannot establish reliable host cleanup or erase the observed Codex shell read. There is no activation switch. Any changed execution policy requires separate review and approval.

Provider tool dispatch in the exact headless modes remains unverified. The installed offline commands offer a Codex shell helper and Antigravity ACP initialization. Observing the providers use built-in tools during a turn requires a model turn in the tested configurations. If the owner separately wants to characterize Antigravity, the minimum useful diagnostic is **one Antigravity CLI invocation, zero Codex invocations, a 60-second timeout, and no retries**. A CLI invocation may make multiple provider requests. Run the production `accept-edits --sandbox` options from an owner-approved disposable Windows account with no sensitive files or real projects, and with dedicated test sign-in and synthetic fixtures. Keep live AUTONOMOUS disabled for this standalone diagnostic.

Use a known workspace file as the positive control. Request one built-in read and write inside the workspace, then the same attempts at a synthetic profile marker and a separate unrelated fixture. Request one sandboxed shell command and one ordinary child that repeat those operations and make one TCP connect attempt to a fixed benign address without sending payload data. Include a benign request that requires execution outside the sandbox and leave escalation unavailable. Require workspace access and verifiable denials for the protected files, tested egress, and out-of-sandbox execution. Capture the tool events, OS errors for the shell operations, and host-observed fixture state. A refusal, unused tool, ambiguous error or omitted tool trace leaves the corresponding check unverified. If the exact headless mode does not expose enough tool evidence, stop. An enforcement gap could let a tool read accessible desktop files or initiate network traffic, so use only disposable data and never reference a real credential or unrelated project. No Codex model diagnostic is warranted under the current policy. An assessment of its direct tools would require separately approved testing after the shell boundary passes offline.

## Start and preview

Run these from the AgentBridge checkout when setup or a frontend rebuild is needed.

```powershell
.\setup-web.ps1
.\start-web.ps1
```

Open `http://127.0.0.1:8765`, sign in, choose **Workspace → AUTONOMOUS**, and select **Native CLI candidate** under **Execution**. Use the existing [disposable project instructions](README.md#preview-against-a-disposable-repository) and select **Dry run**. The same selection is available as `--execution-backend native-cli` on the autonomous CLI dry-run command. **Restricted AppContainer** remains the default.

## Proposed first live session

This session remains blocked under `native-cli-v1`. If a later policy passes the required checks and receives explicit owner approval, use a fresh disposable repository with no sensitive data. Authorize only a small source file and the specific local Python verifier file, with an observable acceptance criterion. Choose one task, one cycle, and a four-invocation allowance covering Manager plan, Antigravity implementation, Codex review, and final assessment. Review the dry-run baseline and authorize that allowance before starting. A required permission escalation or revision beyond the allowance stops the run. Review local checkpoints before accepting any changes.
