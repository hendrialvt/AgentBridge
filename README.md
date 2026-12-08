# AgentBridge v0.1

AgentBridge runs an advisory engineering discussion on Windows with Python 3.12 and the standard library. Antigravity proposes a solution, Codex independently reviews it, and AgentBridge returns the findings to the owner. With two cycles authorized, a revision request sends the previous proposal and findings back to Antigravity for one more review.

## Run from PowerShell

The two CLIs must already be installed and signed in. From the repository directory, preview a run without starting either CLI.

```powershell
Set-Location -LiteralPath 'C:\Users\Dinovaa\Desktop\AgentBridge'
py -3.12 .\agentbridge.py --dry-run "Propose a durable Python task queue."
```

Authorize a real run with the default models and one proposal-review cycle.

```powershell
py -3.12 .\agentbridge.py --execute "Propose a durable Python task queue."
```

Authorize up to two cycles and select the models explicitly.

```powershell
py -3.12 .\agentbridge.py --execute --max-review-cycles 2 --antigravity-model gemini-4-hydrogen-low --codex-model gpt-6.2-sol "Propose a durable Python task queue."
```

Edit `config.json` for defaults, or copy it to `config.local.json` and pass `--config .\config.local.json`. Executable paths must be absolute after expanding environment variables. Defaults are `gemini-4-hydrogen-medium` and `gpt-6.2-sol` with medium Codex reasoning, one cycle, and a 300-second per-call timeout.

## Execution behavior

- Calls run sequentially. One cycle allows two CLI invocations and two cycles allow four. These allowances count launches from AgentBridge. Provider quotas, billing, and any CLI-internal transport behavior are separate.
- Codex uses its read-only shell sandbox, disabled approvals, and ChatGPT sign-in. Antigravity uses plan mode and its terminal sandbox. The installed Antigravity help does not establish a read-only guarantee.
- The bridge runs from its own repository. Both prompts request advisory responses without tool or file operations. Agent responses cannot change the commands, models, permissions, or invocation allowance.
- Structured verdicts are `APPROVE`, `REVISION_REQUIRED`, and `BLOCKED`. The controller validates every verdict and finding before it uses them. Stop a run with Ctrl+C.
- AgentBridge stops on CLI failures, timeouts, cancellation, or malformed responses. It initiates no retry, model escalation, or paid API fallback. It removes common API-key and credential-selection variables from child process environments.

PowerShell exposes the exit status in `$LASTEXITCODE`.

| Code | Outcome |
| --- | --- |
| 0 | Approved or dry run completed |
| 1 | Agent or review error |
| 2 | Command-line, configuration, or local setup error |
| 3 | Blocked verdict |
| 4 | Revision required and invocation allowance exhausted |
| 130 | Cancelled |

## Run history

Each authorized run or dry run writes a unique directory under the Git-ignored `runs\` folder. It contains the assignment, effective configuration, per-invocation responses with session IDs and timings, validated reviews, UTC-stamped events, and the final outcome. Missing tokens are stored as `null` and displayed as unknown when no counts are available. Aggregates for a provider field are unknown if any invocation of that provider omitted the field.

The bridge filters recognized credentials from saved and displayed output and omits raw CLI diagnostics. Use assignments that are safe to pass to both providers. Antigravity receives its prompt as a process argument, which can be visible to local process inspection. The CLIs may maintain their own history outside `runs\`.

## Test

```powershell
py -3.12 -m unittest -v
```

Tests mock subprocesses and make no AI calls. The original proof of concept remains in `bridge.ps1`.
