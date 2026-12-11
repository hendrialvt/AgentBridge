# AgentBridge Studio v0.7.2.1

AgentBridge Studio is a local conversational engineering workspace for Antigravity and Codex on Windows. AgentBridge is the engine behind discussions, scoped implementation, verification, independent review and local Git checkpoints. The original proof of concept remains in `bridge.ps1`.

## Start Studio

Install Python 3.12 and Node.js 22.12 or later with npm. The dashboard uses FastAPI 0.135.1, Uvicorn 0.41.0, React 19.2.4, TypeScript 5.9.3, Vite 7.3.1, and Tailwind CSS 4.2.1. Python dependency pins are in `requirements-web.txt` and frontend dependency pins are in `web/package-lock.json`.

```powershell
.\setup-web.ps1
.\start-web.ps1
```

Open [http://127.0.0.1:8765](http://127.0.0.1:8765). On the first start, AgentBridge creates a local access key. In another PowerShell window opened in the repository, read your key and enter it in the dashboard sign-in form.

```powershell
Get-Content -LiteralPath .\.agentbridge-web\access-key
```

Keep that file private. The browser uses an HTTP-only, same-site session cookie, and you must sign in again after restarting the server or when the session expires. The server binds to IPv4 loopback and validates Host and Origin. Keep it on the local machine.

Studio opens to **Chat**. Use **New chat** to choose **General** or a registered project. A leading `@Codex`, `@Antigravity` or `@Team` overrides the visible recipient selector. Send authorizes one call for a single agent. For Team it authorizes up to two initial calls, Antigravity first, subject to the optional total allowance and earlier stopping conditions. If discussion needs another turn, **Authorize Codex** or **Authorize Antigravity** approves exactly one call in the same discussion.

### Team discussion

The Team options let the owner request a shared conclusion or a deliverable such as separate opinions or a comparison. **Follow the request** lets the first partner interpret the objective in its ordinary turn. If that choice misses the intent, clarify the goal inline before authorizing the next turn. Team exchanges stop at a conclusion, owner question, material blocker, repeated lack of progress, provider or contract failure, the optional invocation allowance, or an owner action. There is no preset discussion round limit.

Each response contains Markdown prose in `summary` with a goal, intent, open questions and material differences. Studio assigns proposal numbers internally and binds each invocation to the proposal snapshot it received. Use `propose` for a material revision, `agree` for full support of that snapshot without changes, or `conclude` for a non-consensus deliverable. Other intents are `respond`, `question`, `disagree`, `ask_owner` and `blocked`. Explain resolved differences in prose and reserve the issue fields for material issues still open. Codex receives a dedicated discussion schema. Antigravity follows the same prompt contract, and Studio validates both outputs locally. Technical details show the raw envelope and sanitized protocol diagnostics. Rejected prose is labeled unvalidated in the conversation.

A material proposal gets a new number and replaces prior agreement. Its author supports it when no material issues are listed. The other partner must explicitly endorse that exact proposal in full. Partial agreement and ordinary acknowledgements do not count. A non-consensus deliverable can end once both partners contribute and one supplies the requested conclusion with no open completion questions. A partner can also explicitly accept an already complete deliverable. Studio preserves the reported differences. The conclusion comes from those turns and creates no engineering approval or checkpoint.

At a completed turn boundary the owner can pause, stop, clarify a choice, or explicitly change the total allowance when authorizing the next call. Owner direction is saved in the conversation and invalidates existing agreement. Refreshing Studio restores the proposal, questions, next speaker and used calls. An interrupted worker with an uncertain turn stays blocked from continuation.

General discussions use a temporary working directory with no project files. For Codex, Studio initializes an empty Git repository there to pass the CLI's working-directory check. Project discussions add the registered project name, written instructions and model defaults. Agents receive a bounded excerpt of earlier Studio discussion messages. Discussion creates no project worktree and authorizes no repository edits. Codex uses read-only mode with shell and web tools disabled through the existing adapter settings. Antigravity uses plan mode with native terminal sandboxing. Desktop-account file and credential access remains possible, and cancellation can miss detached processes.

In a project chat, select **Engineering objective** to open the existing execution form with the project selected. Review the objective and enter your own acceptance criteria. The form shows registered paths and verification commands, models, review settings and invocation allowance. Select **Dry run** to preview setup, or explicitly authorize the live operation. Results and the next supported authorization appear in the chat. **Advanced execution** in the sidebar also opens the standalone form for all existing modes.

Use **Activity** for the current run, **History** for previous runs, and **Technical details** beside a chat turn for its provider replies, usage, verification, findings, diffs and checkpoints. **Projects** supports managing, archiving and restoring registrations. Conversations can be renamed, archived and restored independently. Archive the retired expense-demo project there if it is still active in your installation. Its reference checkpoint is `4b1066f18549b778bc676a820de7e5f413aed099`.

Studio stores thread metadata and ordered owner messages under `.agentbridge-web\conversations\`. Linked run artifacts carry the agent replies and controller events. Keep both directories to preserve chat history. Studio threads are separate from provider-native sessions. A lost response or browser refresh does not replay an accepted submission. An interrupted call remains subject to the engine’s existing recovery rules.

Studio stores projects in the same ignored `projects.local.json` used by the CLI. Defaults and job state are under `.agentbridge-web\`. The storage settings accept optional subfolder names inside the ignored `runs\` and `worktrees\` directories. Verification commands must be explicitly configured with native executables and argument arrays. The web API rejects shell executables, direct Git commands, and inline interpreter evaluation. For Python, use a verifier such as `python.exe -B -m unittest` with an absolute executable path instead of the CLI demo’s inline Python command.

The dashboard permits one active run and shares the live-execution lock with the CLI. It streams controller events and labels agent responses separately. A surviving worker continues across a browser or backend restart. A worker that stopped without a result is marked interrupted, and AgentBridge does not replay model calls. Cancellation uses the engine’s Windows process-tree termination. Programs that detach from that tree may survive forced termination.

### Manual Studio check

1. Start Studio and sign in. Create and rename a General chat, refresh the tab, then archive and restore it from the sidebar.
2. Choose a registered disposable project and open a project chat. Check each recipient and verify that a leading mention changes the displayed recipient and initial call allowance. When ready to spend provider quota, ask Team to reach a shared conclusion about organizing decisions in a local Markdown file. If the partners differ, check the current proposal and next speaker, pause and reload, then authorize that speaker. Check the conclusion or outstanding differences and the cumulative usage in **Technical details**.
3. Open **Engineering objective** from that chat. Enter a small objective and explicit acceptance criteria and run a dry run. For a separately authorized live run, inspect each proposed turn, scope and remaining allowance before using its inline authorization button.
4. At mobile width, open the sidebar, return to the thread and check that messages and fenced code remain readable. Shift+Enter adds a new line on desktop. On touch layouts, use **Send**.

### Roadmap

| Version | Planned focus |
| --- | --- |
| v0.7 | AgentBridge Studio |
| v0.8 | Communication efficiency and persistent provider sessions |
| v0.9 | Shared project memory |
| v0.10 | Private remote access |
| v0.11 | Reduced human intervention within supported execution boundaries |
| v1.0 | Practical personal AI engineering workspace |

The virtual office remains on hold.

## Manager-assisted engineering

Select **ASSISTED** in **Advanced execution** and choose a registered project. Put project-specific guidance in **Project instructions** and approved decisions or conventions in **Project memory**. Enter the objective and acceptance criteria, choose models, set a session invocation allowance, and allow local checkpoints. **Generate Manager plan** authorizes one Codex call. The controller validates task dependencies, allowed paths, criteria, verification references, models and the remaining invocation budget.

The **Plan** tab shows the validated queue and the next eligible task. **Authorize this task** starts one bounded DEVELOP step with Antigravity implementation, configured verification, independent Codex review, and remediation when the remaining budget and review-cycle limit permit it. The last task authorization also covers final verification and one Codex assessment. The Run view shows conversations, provider usage, verification, review findings and local checkpoints. The **Acceptance** tab shows manual acceptance commands.

If the controller rejects a completed Manager plan, the Plan and Conversation views retain the sanitized response and its usage. **Repair Manager plan** requests explicit authorization for one more Codex call within the original session allowance. The Manager receives the validation diagnostic and the previous response, and the controller validates the entire replacement against the original policy and pinned repository baseline. A repaired plan still requires a separate authorization for each task. Each session allows one repair attempt. Uncertain calls stay recorded and are never replayed.

### Manager response contract

| Field | Contract |
| --- | --- |
| `disposition`, `summary`, `tasks` | `READY` supplies at least one ordered task. `BLOCKED` has an empty task list. `summary` is nonempty prose. The session schema caps tasks using the owner task limit and the calls remaining after the Manager request. |
| `id`, `dependencies` | A unique task ID starts with an ASCII lowercase letter and uses only lowercase letters, digits and hyphens, up to 24 characters. Dependencies are distinct exact IDs of other tasks in the same plan. The controller resolves the graph and rejects unknown references, self-dependencies and cycles. |
| `title`, `description` | Nonempty prose of at most 140 and 3,000 characters respectively. Local validation rejects NUL characters. |
| `criteria` | Distinct exact owner IDs, such as `A1`. Put explanations in `description`. The session schema enumerates valid IDs and the controller verifies that the plan covers every criterion. |
| `paths` | Distinct literal, repository-relative files. The schema uses exact paths and authorized directory prefixes. The controller validates canonical paths and rejects private or out-of-scope files. |
| `verification` | Every configured integer verification ID in owner order. The schema constrains the allowed values and count. The controller checks the complete ordered list. |
| `model`, `effort`, `profile` | The schema enumerates allowed Antigravity models, authorized Codex reviewer efforts and supported review profiles. Manager model and effort come from session policy. The controller derives the effective review profile from the requested profile and policy floor. |
| `security_critical` | A boolean that can raise the effective review profile. The controller also checks the task and objective text for security-sensitive work. |
| Task status and invocation budget | The controller initializes tasks as pending and releases them only after their dependencies complete and the applicable execution authorization is present. It reserves two calls per task and one for final assessment. Repair needs one additional approved call. A one-task session needs five initial calls to leave room for one repair. |

The Manager receives a complete JSON example built from the session's authorized values. Invalid replies produce a list of findings with the rejected values and expected contract. An approved repair receives the full list and uses the same schema and validation pipeline. Final assessments use exact owner IDs in `criteria_met`, and `COMPLETE` requires every criterion and an empty blockers list.

ASSISTED uses the desktop-account provider CLIs with the same native sandbox options as bounded DEVELOP. The worktree and Git checks control what AgentBridge accepts as project changes. Files outside the worktree and provider credentials remain at risk, tools may reach the network, and detached processes can survive cancellation. Verification runs with the local account’s permissions. Both AUTONOMOUS backends retain their own readiness gates.

If an authorization is interrupted before its task starts, authorize the eligible task again. A started or uncertain invocation still consumes its reservation and is never replayed. The original repository must still match its pinned commit and the preserved worktree must be clean at its last checkpoint. Tasks depending on uncertain work stay blocked. A failed configured verification stops the task before review. The Manager does not replan automatically, and a failed or interrupted assessment requires manual inspection of the checkpoints.

An Antigravity `SUCCESS` envelope needs a nonempty final response before the controller can verify and review edits. The **Agents** tab shows sanitized stdout, stderr, working directory and command arguments for failed standalone Antigravity calls recorded by this version. A headless permission denial can leave a blank response and exit zero. Inspect the recorded Git diff before deciding how to proceed. An uncertain task remains charged and is ineligible for authorization, even if its worktree is clean.

The Plan tab explains the effective review profile before task authorization. Reviewers block explicit acceptance violations and actionable security vulnerabilities at every profile. PRACTICAL focuses on material defects in normal use. STANDARD includes material failures in realistic edge cases. STRICT adds consequential adversarial, concurrency and transaction cases. Severity describes impact. The independent reviewer records the criterion or policy reason for blocking, and findings that are only advisory permit approval.

A completed `REVISION_REQUIRED` review can offer **Continue revision** after a cycle or allowance stop. This authorizes one new cycle and displays the exact increase, if any, to preserve a final assessment reservation. The controller checks the saved branch, checkpoint, authorized paths and exact reviewed diff before starting. The continuation reuses the previous findings and saved review profile, and all prior calls remain charged. A changed worktree or an uncertain call blocks continuation. The dashboard shows the latest review verdict separately from the eventual objective assessment.

### First supervised disposable-project demonstration

1. Run `.\setup-web.ps1` when dependencies or the frontend build need setup, then run `.\start-web.ps1` from the checkout. Sign in at `http://127.0.0.1:8765`.
2. Create the clean, committed queue fixture from [the disposable repository example](#preview-against-a-disposable-repository). Register it in **Projects** with `.` as its working directory and only `queue_demo.py` as an allowed edit. Configure the full Python executable path followed by `-B`, `-m`, `unittest` on separate argument lines.
3. In **Workspace → ASSISTED**, enter the objective “Implement queue normalization” and criterion “`normalize` trims whitespace and lowercases input.” Allow one task, one review cycle, four total calls and local checkpoints. Choose the installed models and run **Dry run** first.
4. Open the assignment again, acknowledge the desktop-account limits, and select **Generate Manager plan**. Inspect the plan’s dependencies, file scope and criterion. Select **Authorize this task** when satisfied.
5. Inspect the implementation conversation, verification, independent review and final assessment. Review the local checkpoint and accept it manually if appropriate. The four-call allowance covers planning, implementation, review and assessment.

## COLLABORATE

COLLABORATE uses the same Git worktree, provider adapters, review policies and per-call journal as bounded development. Register a project with allowed source paths and verification commands in **Projects**. In **Advanced execution**, enter the objective and acceptance criteria, and select the preferred models. Optionally set a total invocation ceiling or choose **Discuss with Codex first**. For a direct assignment, the first authorized turn goes to Antigravity for implementation. The agents can exchange proposals and criticism, and Codex independently reviews verified changes. There is no task graph, fixed review-cycle count or separate Manager assessment.

Live execution uses supervised desktop-account calls. The first authorization and each **Authorize** action covers one provider invocation. After an implementation turn, the controller checks the scope and runs the registered verification commands. A passing result goes to independent review. A failure goes to a discussion of the failure before another edit. Completion requires a nonempty scoped diff, passing verification, an independent approval covering every criterion, and a local checkpoint. Advisory findings can remain. Git worktrees, prompt restrictions and supervision provide no OS-level isolation. Review policy and provider permissions remain separate from reasoning roles. AUTONOMOUS still uses its own readiness gate.

The owner can leave a session paused between turns, enter additional instructions, explicitly increase an existing ceiling, or stop the collaboration. Active cancellation may make a call uncertain. A clean turn boundary can continue only against the preserved checkpoint, diff and file inventory. Calls that may have run are never silently replayed. Repeated worktree states, unchanged verification failures, repeated blockers or discussion without an actionable proposal pause the session. Clarification and progress pauses require new owner direction. The conversation shows the stop reason, verification status, changed files, latest review and checkpoint evidence alongside the actual provider messages.

Discussion records an intent and a prose summary. Only an independent review can supply a verdict and criterion coverage. If a completed discussion response fails validation and the worktree is unchanged, the owner can authorize a fresh discussion turn against the same worktree. The rejected call and any reported usage still count. An older initial Codex turn rejected for returning a review can use the same action after AgentBridge verifies its saved response and clean baseline.

The controller keeps the full journal locally and sends the fixed objective and criteria, selected owner memory, latest proposal and verification, unresolved findings, recent messages and a scoped diff. Independent review receives the full canonical diff. Provider-reported tokens are shown separately from the size of AgentBridge's prompt. The installed Antigravity CLI exposes `--conversation`. Implementation turns can reuse an ID from a completed implementation turn under the same worktree and flags. Antigravity readings for resumed conversations are recorded separately because they can represent session totals. They are excluded from per-call token totals, and each invocation is still counted once. Discussion runs separately from that implementation conversation. Codex continues to use ephemeral execution and receives the saved local context on each call. [Antigravity conversation and usage documentation](https://antigravity.google/docs/cli/headless/)

To demonstrate the continuous engine without provider calls, run `.\.venv-web\Scripts\python.exe -m unittest -v test_collaborate` from the checkout. The expense-review fixture covers three independent reviews, including an advisory-only approval. For a supervised dashboard demonstration, run `.\setup-web.ps1` to install dependencies or rebuild the frontend, then `.\start-web.ps1`. Use the disposable queue project described below, choose **COLLABORATE**, and authorize the first turn. Review the diff and verification in the conversation view, then authorize the independent review. The checkpoint remains local for manual acceptance.

Use **Continue revision** on an existing ASSISTED run to retain its reviewed worktree, findings, and usage. A new COLLABORATE session starts from the registered repository's clean, pinned baseline. COLLABORATE is available in the dashboard.

## Autonomous sessions

AUTONOMOUS starts with an owner objective, explicit acceptance criteria and a one-time policy authorization. A tools-disabled Codex Manager proposes a structured plan. Python validates the task graph, allowed paths, model routing, review floors, verification references and available calls. The controller runs eligible tasks sequentially through the same implementation, verification and review loop as DEVELOP. Approved tasks receive local checkpoints on a shared session branch. The controller runs final regression verification and requests a structured Manager assessment before reporting objective completion. Acceptance remains manual.

The default policy allows three tasks, two cycles per task and twelve total calls, including planning and assessment. The hard ceilings are six tasks and 26 calls. Remediation starts only when its review and the reserved remaining work still fit. **Refresh model lists** reads the Antigravity catalog and bundled Codex catalog without inference. Live sessions validate against the installed catalogs. Model recommendations stay within the authorized list.

Conversation is the default run view. The Plan tab shows Manager recommendations alongside controller-recorded task states, reviews and checkpoints. Project memory separates owner-approved decisions, conventions and specifications from prior outcomes and Manager recommendations.

### Isolation and recovery

Start the dashboard with `.\start-web.ps1`. In **Advanced execution**, select **AUTONOMOUS** and check readiness under **Execution**. The trusted snapshot and Python verification paths passed offline tests. Live execution and resume stay blocked while access to provider credentials from agent-launched subprocesses remains unresolved. The dashboard supports dry runs and provider sign-in checks. See the [Windows isolation report](ISOLATION.md).

The [autonomous execution architecture](ARCHITECTURE.md) compares the restricted backend with desktop alternatives. To preview the desktop candidate, select **Native CLI candidate** under **Execution**, or use `--execution-backend native-cli` with the autonomous CLI dry run. See the [Native CLI policy and activation requirements](NATIVE_CLI.md).

Run the offline boundary probe from the checkout using the Python installed by setup. It creates a temporary per-user AppContainer and disposable fixtures, runs local tests, and prints the effective worker and child tokens. Keep test repositories under `disposable-projects\` or at `demo-project\` and use fixtures without sensitive data.

```powershell
.\.venv-web\Scripts\python.exe -B .\isolation_probe.py
.\.venv-web\Scripts\python.exe -B .\isolation_probe.py --check-tools
```

An interrupted dashboard session can resume only after explicit owner authorization, with its original policy and cumulative allowance. The preserved worktree must still match its recorded checkpoint. Uncertain calls are counted and their tasks are not replayed. Independent pending tasks can continue, while tasks that depend on uncertain work remain blocked. An attempted final assessment is never replayed. Manager recommendations do not create new tasks after plan validation, and path, criterion and command references bound executable scope. Human intent in free-text task descriptions cannot be proven mechanically.

### Preview against a disposable repository

From the AgentBridge directory, create a new fixture and use the checked-in examples. This dry run reads the baseline and validates the policy. It generates no Manager plan, model call or worktree.

```powershell
$git = (Get-Command git.exe -CommandType Application -ErrorAction SilentlyContinue).Source
if (-not $git) { $git = Join-Path $env:ProgramFiles 'Git\cmd\git.exe' }
$env:AGENTBRIDGE_AUTONOMOUS_DEMO = Join-Path (Get-Location).Path ('disposable-projects\queue-' + [guid]::NewGuid().ToString('N'))
$env:AGENTBRIDGE_PYTHON = py -3.12 -c "import sys; print(sys.executable)"
New-Item -ItemType Directory -Path $env:AGENTBRIDGE_AUTONOMOUS_DEMO | Out-Null
@'
def normalize(value):
    return value
'@ | Set-Content -Encoding ascii (Join-Path $env:AGENTBRIDGE_AUTONOMOUS_DEMO 'queue_demo.py')
@'
import unittest
from queue_demo import normalize

class QueueTests(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(normalize("  SAMPLE  "), "sample")
'@ | Set-Content -Encoding ascii (Join-Path $env:AGENTBRIDGE_AUTONOMOUS_DEMO 'test_queue_demo.py')
& $git -C $env:AGENTBRIDGE_AUTONOMOUS_DEMO init -b main
& $git -C $env:AGENTBRIDGE_AUTONOMOUS_DEMO add -- queue_demo.py test_queue_demo.py
& $git -C $env:AGENTBRIDGE_AUTONOMOUS_DEMO -c 'user.name=AgentBridge Demo' -c 'user.email=demo@example.invalid' commit -m 'Create disposable baseline'
py -3.12 .\agentbridge.py --mode autonomous --project autonomous-demo --projects .\projects.autonomous.example.json --git-executable $git --policy .\autonomous.policy.example.json --criteria "normalize trims and lowercases input." --dry-run "Implement queue normalization."
```

To use the dashboard, register the same absolute repository path on **Projects**. Enter `.` as the working directory, both fixture files as allowed paths, and the absolute Python path followed by `-B`, `-m`, and `unittest` on separate argument lines. In **Advanced execution**, select **AUTONOMOUS**, enter the objective and criterion, confirm the target is disposable and authorize checkpoints in the policy, then select **Dry run**. The full implementation and remediation sequence can be tested with the mocked agents in `test_autonomous.py`.

Git worktrees isolate Git changes. Antigravity’s terminal sandbox does not establish filesystem confinement to the worktree, so use trusted, disposable targets without sensitive data. Verification commands run with the local account’s permissions. History contains sanitized logs. Large diff previews can be truncated in the dashboard, with the original artifact retained locally. Manual acceptance commands are available for copying.

### Review profiles

Choose **Practical**, **Standard**, or **Strict** in **Advanced execution**, or pass `--review-profile PRACTICAL`, `--review-profile STANDARD`, or `--review-profile STRICT` through the CLI. Standard is the default. Every profile instructs Codex to respect explicit acceptance requirements and report genuine security defects. DEVELOP approval requires successful configured verification under every profile.

## Discuss

The original invocation still defaults to DISCUSS. One proposal-review cycle is the default. Two cycles allow up to four sequential CLI invocations.

```powershell
Set-Location -LiteralPath 'C:\Users\Dinovaa\Desktop\AgentBridge'
py -3.12 .\agentbridge.py --mode discuss --dry-run "Propose a durable Python task queue."
py -3.12 .\agentbridge.py --mode discuss --execute "Propose a durable Python task queue."
```

## Set up a disposable project

Use a fresh PowerShell session from the AgentBridge directory. The commands create an ignored local demonstration repository, abort if it already exists, and use the checked-in example project configuration.

```powershell
$git = (Get-Command git.exe -CommandType Application -ErrorAction SilentlyContinue).Source
if (-not $git) { $git = Join-Path $env:ProgramFiles 'Git\cmd\git.exe' }
if (-not (Test-Path -LiteralPath $git -PathType Leaf)) { throw 'Set $git to the absolute path of git.exe.' }
$env:AGENTBRIDGE_DEMO = Join-Path (Get-Location).Path 'demo-project'
$env:AGENTBRIDGE_PYTHON = py -3.12 -c "import sys; print(sys.executable)"
if (Test-Path -LiteralPath $env:AGENTBRIDGE_DEMO) { throw 'demo-project already exists.' }
New-Item -ItemType Directory -Path (Join-Path $env:AGENTBRIDGE_DEMO 'src') | Out-Null
& $git -C $env:AGENTBRIDGE_DEMO init -b main
@'
def normalize(value):
    return value
'@ | Set-Content -Encoding ascii (Join-Path $env:AGENTBRIDGE_DEMO 'src\queue_demo.py')
& $git -C $env:AGENTBRIDGE_DEMO add -- src/queue_demo.py
& $git -C $env:AGENTBRIDGE_DEMO -c 'user.name=AgentBridge Demo' -c 'user.email=demo@example.invalid' commit -m 'Create demo baseline'
if ($LASTEXITCODE -ne 0) { throw 'Demo baseline commit failed.' }
```

## Develop

Preview a run, then explicitly authorize implementation. The dry run checks the local Git baseline without starting either agent, running verification, or changing the target repository.

```powershell
py -3.12 .\agentbridge.py --mode develop --project demo --projects .\projects.example.json --git-executable $git --dry-run "Implement normalize(value) to trim whitespace and convert to lowercase."
py -3.12 .\agentbridge.py --mode develop --project demo --projects .\projects.example.json --git-executable $git --execute "Implement normalize(value) to trim whitespace and convert to lowercase."
```

DEVELOP requires a clean target and uses a unique branch and worktree. It inventories tracked, staged, and untracked changes, including ignored files in the worktree. It runs the configured verification commands and sends the scoped diff, relevant source and verification results to Codex. A verification failure stops the run before review. A run is approved only after successful verification and an approved structured review. With two cycles authorized, a revision request can trigger one remediation and another verification and review.

## Audit

AUDIT calls Codex once. By default it reviews the existing repository and its in-scope working-tree changes against HEAD. Pass `--base` to include changes relative to a specific commit or ref.

```powershell
py -3.12 .\agentbridge.py --mode audit --project demo --projects .\projects.example.json --git-executable $git --execute "Review the normalize API for edge cases."
$auditBase = & $git -C $env:AGENTBRIDGE_DEMO rev-list --max-parents=0 HEAD
py -3.12 .\agentbridge.py --mode audit --project demo --projects .\projects.example.json --git-executable $git --base $auditBase --execute "Review changes to normalize since the demo baseline."
```

## Configure projects and models

Copy `projects.example.json` to the Git-ignored `projects.local.json` for your own named projects. Set the absolute repository path, the authorized working directories, allowed source paths, verification commands, and instructions. Use forward slashes for repository-relative paths, with a trailing slash for an allowed subtree. The first working directory is the agent’s starting directory. Verification `cwd` values must match an authorized working directory. Every verification command takes an argument array whose first entry is an absolute native executable path.

Agent defaults come from `config.json` or a file passed with `--config`. A named project can override both models and reviewer reasoning. CLI options take precedence. Defaults are `gemini-4-hydrogen-medium` and `gpt-6.2-sol` with medium reasoning and a 300-second per-call timeout.

```powershell
py -3.12 .\agentbridge.py --mode develop --project demo --projects .\projects.example.json --git-executable $git --max-review-cycles 2 --antigravity-model gemini-4-hydrogen-medium --codex-model gpt-6.2-sol --codex-reasoning-effort high --dry-run "Implement normalize(value) to trim whitespace and convert to lowercase."
```

## Inspect and manually accept changes

After a development run, read the worktree and branch printed in the terminal or saved in `result.json`. From AgentBridge, this selects the latest saved development run with a worktree. Confirm it is the intended demo run before accepting anything.

```powershell
$run = Get-ChildItem -Path .\runs\*\result.json -File | Sort-Object LastWriteTime -Descending |
    ForEach-Object { Get-Content -Raw -LiteralPath $_.FullName | ConvertFrom-Json } |
    Where-Object { $_.mode -eq 'develop' -and $_.project -eq 'demo' -and $_.worktree } |
    Select-Object -First 1
if (-not $run) { throw 'No demo worktree found.' }
& $git -C $run.worktree status --short --untracked-files=all
& $git -C $run.worktree diff HEAD --
```

Inspect any untracked files separately. Once you accept the implementation and confirm the target branch is ready, commit the intended file in the worktree and apply that commit yourself.

```powershell
& $git -C $run.worktree add -- src/queue_demo.py
& $git -C $run.worktree commit -m 'Implement demo normalize'
if ($LASTEXITCODE -ne 0) { throw 'Worktree commit failed.' }
& $git -C $env:AGENTBRIDGE_DEMO status --short --branch
& $git -C $env:AGENTBRIDGE_DEMO cherry-pick $run.branch
```

## Isolation and run history

- Git worktrees isolate Git changes. Antigravity uses plan mode for DISCUSS and `accept-edits` for DEVELOP, with its terminal sandbox in both modes. Its installed help does not establish filesystem confinement or enforce the source allowlist. Use disposable targets with no sensitive data. Codex uses its read-only shell sandbox. Scope checks apply to the context supplied by the bridge.
- AgentBridge rejects unsupported links and reparse points in inspected trees, checks Git state around agent and verification calls, and declines approval on unexpected changes. These checks observe the state at those checkpoints. Verification commands run with the current account’s filesystem permissions.
- A process-owned lock prevents simultaneous AgentBridge development sessions against the same Git common directory. If an earlier version left a legacy `agentbridge-develop.lock` directory, confirm that process has stopped before removing the stale directory. Ctrl+C attempts Windows process-tree cancellation. Branches and worktrees are preserved after both success and failure.
- AgentBridge initiates no merge, push, reset, retry, model escalation, or paid API fallback. Invocation allowances count launches from AgentBridge. Provider quotas, billing, and CLI-internal transport behavior are separate.
- The Git-ignored `runs\` directory contains assignments, configuration, Git baselines, inventories, diffs, verification output, reviews, events, usage, and outcomes. Per-field usage is unknown if any corresponding invocation omits it. Logs filter recognized credentials. Scoped diff artifacts exclude unauthorized paths and may contain redactions. Inspect the preserved worktree for the exact changes. The CLIs may maintain separate local history, and Antigravity’s process arguments can be visible to local process inspection.

| Exit code | Outcome |
| --- | --- |
| 0 | Approved or dry run completed |
| 1 | Agent, review, Git, or verification error |
| 2 | Command-line or local setup error |
| 3 | Blocked verdict |
| 4 | Revision required after the authorized calls, or audit findings requiring changes |
| 130 | Cancelled |

## Test

```powershell
.\.venv-web\Scripts\python.exe -m unittest -v
Push-Location .\web
npm.cmd test
npm.cmd run typecheck
npm.cmd run build
Pop-Location
```

Tests use mocked agents, local verification commands, and temporary Git repositories. They make no live AI calls.
