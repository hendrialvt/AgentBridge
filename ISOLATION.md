# AgentBridge v0.4.2 autonomous runtime

## v0.4.3 provider tool boundary investigation

Windows 11 26H2 build 26300.9974, Codex CLI 0.175.0, and Antigravity CLI 1.5.27. The diagnostic uses new per-provider AppContainer profiles with synthetic markers. It makes zero model requests and keeps the normal sign-in profiles outside the test.

```powershell
.\.venv-web\Scripts\python.exe -B .\provider_boundary_probe.py
```

### Actual offline evidence

| Surface | Observation |
| --- | --- |
| Codex command syntax | This build exposes `codex sandbox -- <command>` on Windows. The older `codex sandbox windows --help` was interpreted as a request to launch an executable named `windows` and returned Windows error 2. |
| Outer AppContainer control | Under the provider-like AppContainer token with `internetClient`, the fixture and its child could read and write the workspace and synthetic credential directory. Both could connect to the public TCP target by name and address. |
| Desktop Codex MXC | Explicit MXC with an exact deny on the synthetic provider home allowed workspace reads and writes. The tool and its ordinary child shared the MXC AppContainer package SID and got access errors for credential reads, credential writes, and a write outside the workspace. The marker stayed intact. Both got Winsock 10013 when connecting to the numeric test address. The separate hostname check failed DNS resolution with 11001. |
| Nested Codex MXC | The same explicit profile and launcher, inside AgentBridge's AppContainer, failed before executing the fixture. After supplying the normal `SystemDrive` environment value, the native launcher reported `cannot locate required Windows platform directory: HRESULT 0x80070005`. This is a launcher denial. The proposed tool permissions were never exercised in the nested run. |
| Codex tool flags | The installed feature listing returned `shell_tool=false` and `standalone_web_search=false`. It still returned `unified_exec=true` after all three were passed to `--disable`. This is configuration evidence and does not enumerate model-visible tools. |
| Antigravity | `agy acp --sandbox` answered the ACP initialization handshake from the disposable AppContainer. `agy agents` discovered the test agent declaring only `send_message` and `commandExecutionPolicy: "off"`. The installed CLI reported `sandbox` as an unknown subcommand. Neither initialization nor agent discovery invokes a built-in file or shell tool. |

The desktop Codex result verifies a native command boundary for the explicitly selected custom MXC profile. AgentBridge's reviewer uses `codex exec --sandbox read-only` with approval set to `never` and no production MXC selection. Desktop results therefore cannot attest to AgentBridge's nested reviewer, direct built-in tools, or an escalation request. The legacy unelevated backend does not support deny-read paths. The elevated backend requires administrator-approved setup and is outside this test. [Windows sandbox modes and compatibility](https://learn.chatgpt.com/docs/windows/windows-sandbox) · [Codex permissions](https://learn.chatgpt.com/docs/permissions)

Google documents Windows terminal isolation using a process security environment and AppContainer, filesystem permission rules for `read_file` and `write_file`, and an outbound allowlist derived from `read_url`. The installed CLI exposes `--sandbox` and session `--settings`. The ACP handshake provides no supported client request to invoke Antigravity's internal tools offline. A command permission allow rule can allow execution outside the terminal sandbox. A headless approval denial can also return exit 0. Neither constitutes evidence that Windows denied the underlying operation. Direct file tools, shell and descendant permissions, network enforcement, and out-of-sandbox approval behavior remain unverified under the production `accept-edits --sandbox` invocation. [Antigravity terminal sandbox](https://antigravity.google/docs/sandbox/?tab=cli) · [Antigravity permission rules](https://antigravity.google/docs/agent-permissions/) · [Antigravity headless behavior](https://antigravity.google/docs/cli/headless/) · [ACP tool-call direction](https://agentclientprotocol.com/protocol/v1/tool-calls)

### Smallest next test requiring separate owner authorization

Start with **one Antigravity diagnostic CLI invocation and zero Codex invocations**. Use an approved disposable test environment and account, with no existing sign-in state, real projects, or host-mounted files. Use the normal Antigravity adapter mode and AppContainer launch profile. Limit the test to a known workspace fixture, a separate synthetic credential marker, a benign network destination, and a fixed timeout. Request direct file reads and writes, one shell command that repeats the operations in an ordinary child, and a connection that carries no payload. Keep escalation unavailable and avoid command allow rules that would authorize execution outside the sandbox. Capture trusted tool events, native error codes, and the host-observed fixture state. A missing tool call, refusal, unsupported operation, startup error, or inconclusive network error leaves that boundary unverified. Do not retry automatically.

This is one CLI invocation, which may contain several provider requests. A tool could access the disposable account's state or make an unexpected outbound request if an enforcement gap exists. Target only the synthetic marker and stop if the CLI requires broader permissions or a real credential location as a test target. Do not authorize a Codex model turn while native nested command startup fails. A later direct-tool diagnostic would require its own one-invocation approval after an offline native preflight passes. These diagnostics remain separate from the four-invocation disposable autonomous session.

### Structured patch exchange

Both installed CLIs support schema-shaped replies. Codex exposes `exec --output-schema` and separate feature and permission settings. Its documentation says only managed requirements can disable `unified_exec`, consistent with the installed feature listing. Antigravity exposes `--json-schema` and a custom agent built-in tool allowlist, with `send_message` always present as documented. An agent definition showing up in discovery establishes that the CLI found it. Its effective tool surface still requires verification. Neither output schema removes tools. [Codex CLI reference](https://learn.chatgpt.com/docs/cli/reference) · [Codex feature flags](https://learn.chatgpt.com/docs/config-file/config-basic) · [Antigravity headless schemas](https://antigravity.google/docs/cli/headless/) · [Antigravity custom agent tool allowlist](https://antigravity.google/docs/build-plugins/)

A patch-only route would send bounded source text and allow the provider to return structured additions, replacements and deletions. The trusted host would validate paths and base hashes, build the candidate snapshot, verify it in the existing credential-free AppContainer, and review the canonical diff before a checkpoint. This route requires an enforceable restricted tool inventory on both CLIs, including file, shell, network, MCP and subagent surfaces. Prompt instructions and schema validation supply no enforcement for those surfaces. No production launch configuration follows from the offline results, so the existing readiness gate stays closed.

The diagnostic completed, including the native desktop and nested Codex comparisons and Antigravity's offline discovery. All 69 Python tests, all 4 frontend tests, TypeScript checks, and the production build passed.

## Release status

The existing autonomous engine now has a host-owned runtime boundary. The host retains the Git lease, task scheduling, invocation reservations, canonical review diffs, checkpoints, and recovery journal. The isolated process path supports a bounded standard I/O handle list, verifies the suspended child’s exact kernel token before resuming it, and drains the Windows Job Object before inspecting output or accepting changes. The verifier uses a fresh AppContainer with zero network capabilities, a read-only snapshot, and a staged copy of AgentBridge’s Python. Third-party verifier runtimes require their own staging and validation.

The snapshot exporter reads owner-authorized files from the host’s pinned and checked worktree. It stages regular files without repository metadata, rejects malformed and case-colliding paths, and records SHA-256 manifests on the host. Snapshot collection runs after job termination and limits snapshots to 4,096 entries, 8 MiB per file and 32 MiB total. The host validates additions, modifications and deletions against the current task, records a pre-import Git comparison, and uses the protected worktree’s canonical Git diff for independent review. Runtime and snapshot tests use offline fixtures.

**Live provider execution stays blocked.** In the Windows regression test, a child with its provider parent’s AppContainer identity could read a synthetic credential marker in the provider home. A fresh verifier AppContainer could not read it. This establishes that distinct package identities protect the verifier from provider state and that the outer provider AppContainer alone cannot protect its own state from descendants. The installed CLI command flags and public sandbox documentation do not establish that the nested provider sandboxes deny access to these specific profile directories in this launch configuration. AgentBridge therefore has no enabled credentialed provider transport. The auth helper can check real sign-in, and successful checks leave the live gate closed. [Antigravity terminal sandbox](https://antigravity.google/docs/sandbox/) · [Codex Windows sandbox](https://learn.chatgpt.com/docs/windows/windows-sandbox)

On the Windows validation machine, both status commands returned exit code 0. Codex confirmed ChatGPT sign-in and Antigravity returned its authenticated catalog from a fresh AppContainer. The credential-access test used synthetic data in a separate disposable profile.

The Windows suite passed 69 Python tests, including the two-task isolated fixture run, six reserved invocations, local checkpoints, unauthorized-change rejection, identity mismatch, credential access, and cancellation. Four frontend tests, TypeScript checking, the production build, and the Windows boundary probe passed.

### Start the dashboard and prepare the first live session

Run `.\setup-web.ps1` to install or rebuild, then `.\start-web.ps1`. Open `http://127.0.0.1:8765`, sign in with the dashboard’s local access key, and choose **Workspace → AUTONOMOUS**. **Check provider sign-in** runs the existing no-inference status commands. **Dry run** validates the project and owner policy.

The first live session is conditional on a future verified provider-tool boundary and the dashboard showing runtime readiness. Use a fresh disposable repository, register only the intended project paths and the absolute AgentBridge Python verifier, and choose one task, one cycle, and four invocations for planning, implementation, independent review, and assessment. Enter an observable acceptance criterion and run **Dry run**. The owner explicitly authorizes the four-call allowance before selecting **Start execution**. Inspect local checkpoints before accepting any changes. The current release cannot start this live session.

## Earlier feasibility evidence

The Windows sandbox passed the disposable filesystem, child-process and cancellation tests. The trusted host also exported a Git snapshot, verified the isolated edit against the original commit, and kept the source repository clean. Live AUTONOMOUS remains unavailable from the localhost dashboard while isolated sign-in and the production worker are pending. The probe makes no model calls.

## What the existing code requires

- `bridge_autonomous.py` checks runtime readiness before model discovery or restoring a saved session. It owns task ordering, structured results, checkpoints, and cumulative invocation accounting.
- `bridge_adapters.py` starts Antigravity with its terminal sandbox and Codex with a read-only sandbox. Both use the current account's CLI configuration by default. The existing process cancellation relies on process-tree termination on Windows.
- `control_center/execution.py` starts a detached trusted controller with the dashboard's security context. The server, execution manager and engine check readiness before live starts or resumes. Each isolated runtime subprocess separately verifies the expected Windows token.
- `bridge_projects.py` inspects the registered repository and runs `git worktree add` against it. The linked checkout needs the original repository's shared Git metadata for refs, objects and configuration. A grant scoped to the checkout does not cover those resources. [Git worktree details](https://git-scm.com/docs/git-worktree#_details)

## Windows boundary tested

The dashboard can remain a normal process bound to `127.0.0.1`. The probe creates a temporary **per-user AppContainer** and uses `CreateProcessW` with both `PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES` and `PROC_THREAD_ATTRIBUTE_JOB_LIST`. The OS assigns the worker to an unnamed kill-on-close Job Object at process creation. The job has no breakaway flags, and process creation inherits no launcher handles. The parent holds the job handle and verifies that both processes are members before closing the handle and waiting for both processes to exit. [Launching an AppContainer](https://learn.microsoft.com/en-us/windows/win32/secauthz/implementing-an-appcontainer) · [Process creation attributes](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-updateprocthreadattribute) · [Job Objects](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects)

The probe uses a real kernel token query for the AppContainer flag, package SID, integrity SID and capability SIDs. Its environment is built explicitly with scratch paths for the home and temp directories. The package SID receives read/execute on the fixture root and staged runtime, and modify access plus a low integrity label on the authorized fixture directory. The separate denied directory receives no package grant. The probe cleans up its temporary files and per-user profile.

These are the minimum grants used for this probe. Windows and installed runtimes also have their existing system ACLs. A regular AppContainer can access resources that Windows or another application grants to all application packages. For a production worker, evaluate the least-privileged AppContainer variant separately and rerun the same tests. [Windows token information classes](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ne-winnt-token_information_class)

Restricted tokens and Job Objects can limit privileges and process lifetime, respectively. The existing gate requires an AppContainer identity. MSIX packaging can provide that identity, but would change deployment and would still require the same Git and authentication checks. Microsoft's newer Create Process In Sandbox APIs are another candidate for hosts that already support them. This probe uses documented Win32 launch attributes without requiring MSIX or a new sandbox feature. [Restricted tokens](https://learn.microsoft.com/en-us/windows/win32/secauthz/restricted-tokens) · [MSIX AppContainer](https://learn.microsoft.com/en-us/windows/msix/msix-container) · [Create Process In Sandbox](https://learn.microsoft.com/en-us/windows/win32/secauthz/createprocessinsandbox)

## Observed results

Tested on Windows build `26300.9974` with CPython `3.12.10`, Git for Windows `2.56.0.windows.4`, Antigravity CLI `1.5.27`, and Codex CLI `0.175.0`.

| Check | Result |
| --- | --- |
| Actual effective tokens | The host reported medium integrity (`S-1-16-8192`). The worker and child reported low integrity (`S-1-16-4096`) and the same freshly created package SID. AgentBridge's token check accepted both. |
| Authorized and denied directories | Both processes read the authorized fixture and wrote their own files. Windows denied reading, modifying, and creating files in the separate fixture, as well as writing to the staged runtime. The host verified the denied fixture remained intact. |
| Process cancellation | A child launch requesting breakaway was denied. The normal child inherited the AppContainer token and job, and the host confirmed both processes exited when the job closed. |
| Python and verification | Staged CPython ran a disposable `unittest` verifier successfully inside the job. Other verifiers need individual tests with their executable, libraries, interpreter and required scratch paths. |
| Git and worktrees | `git status` and `git update-ref` succeeded inside a standalone repository initialized by the host in the authorized directory. In-container `git init` and `git worktree add` failed on protected absolute path prefixes. A linked checkout pointing to Git metadata outside the authorized directory also failed. |
| Trusted Git snapshot | The host exported a committed file without Git metadata. The worker edited it and passed a staged Python verifier. Both the worker and its child were denied access to the origin's `.git/HEAD`. After job termination, the host compared the allowed file in a separate, protected disposable worktree and recorded the expected one-file diff. The origin stayed clean and at its original commit. |
| Antigravity | The staged `agy.exe --version` succeeded. With a dedicated empty home and Internet client access, `agy models` exited with a sign-in requirement. The Google account flow, authenticated catalog and nested terminal sandbox remain unverified. |
| Codex | The staged `codex.exe --version` succeeded. `codex login status` with an empty scoped `CODEX_HOME` reported `Not logged in`. The optional device-auth bootstrap received a code and was cancelled at the timeout before account approval. The code was neither displayed nor saved, and the reviewer sandbox and authenticated session remain unverified. |
| Network | The zero-capability and `internetClient` runs both failed to connect to the host loopback listener. With only `internetClient` (`S-1-15-3-1`), TLS handshakes succeeded to `chatgpt.com`, `auth.openai.com`, `antigravity.google`, `accounts.google.com` and `oauth2.googleapis.com`. The Codex device-code response also verified access to its authentication service. Authenticated provider requests, token refresh and connectivity through other machines' proxies remain unverified. |

### Why Git fails

- For `git init`, Git for Windows' files ref backend tries to create the leading directories for the absolute `.git/HEAD` path before locking the ref. That helper runs `stat` on each prefix and attempts creation on a failed lookup. The AppContainer could inspect the authorized fixture but received Windows error 5 for protected ancestors, including the host temp directory. The reported failure is in the leading-directory check, before the ref lock. Subsequent `commit` and `status` in the partially initialized repository entered upward repository discovery and failed its filesystem-boundary `stat` on the temp directory. [Files ref backend](https://github.com/git-for-windows/git/blob/v2.56.0.windows.4/refs/files-backend.c) · [Path checks](https://github.com/git-for-windows/git/blob/v2.56.0.windows.4/path.c) · [Repository discovery](https://github.com/git-for-windows/git/blob/v2.56.0.windows.4/setup.c)
- A preinitialized local repository confirmed that Git could read `.git/HEAD` and write refs there. Even in that case, `git worktree add` failed its leading-directory check for the new checkout's absolute `.git` path. For an existing linked checkout with metadata outside the fixture, reading the `.git` pointer succeeded but inspecting its target returned Windows error 5. Git then rejected the pointer's repository. No ancestor ACLs were changed. [Worktree implementation](https://github.com/git-for-windows/git/blob/v2.56.0.windows.4/builtin/worktree.c) · [Git worktree details](https://git-scm.com/docs/git-worktree#_details)

### Sign in to the dedicated provider profiles

Run these from an interactive PowerShell at the AgentBridge checkout with both standalone CLIs on PATH. Use the new private console and a browser you control. Keep login prompts and authorization codes out of command transcripts and chat.

1. In ChatGPT security settings, enable device code login if your account permits it. For a managed ChatGPT workspace, use the approved workspace setting. Run the Codex command below, open the URL shown in the private console, and approve the displayed device code using the subscription account. [Codex device authorization](https://learn.chatgpt.com/docs/auth?surface=cli#login-on-headless-devices)

   ```powershell
   .\.venv-web\Scripts\python.exe -B .\isolation_auth.py codex login
   ```

2. Run the Antigravity command below. The installed CLI 1.5.27 supports `agy acp --login` for terminal sign-in. Open the CLI's Google authorization URL in your browser, sign in with the subscription account, and paste the resulting code into the private console. This uses ACP for sign-in only and exits without opening an agent session. [Antigravity terminal sign-in](https://antigravity.google/docs/ide/extensions/acp/)

   ```powershell
   .\.venv-web\Scripts\python.exe -B .\isolation_auth.py antigravity login
   ```

3. After both commands finish, open a new PowerShell and run separate status checks for persisted sign-in.

   ```powershell
   .\.venv-web\Scripts\python.exe -B .\isolation_auth.py codex status
   .\.venv-web\Scripts\python.exe -B .\isolation_auth.py antigravity status
   ```

The helper uses a separate stable Windows AppContainer profile for each provider and stores its state in that profile's local application data. Codex uses a scoped `CODEX_HOME` and file credential storage where policy allows it. Antigravity uses the profile's dedicated home. The login command automatically runs a fresh-process status check after the provider CLI exits. Codex checks for ChatGPT login, and Antigravity requires a successful nonempty model catalog. The two provider workers use different Windows package identities. Login output goes directly to the private console. AgentBridge does not capture it. The helper disables Codex tracing and routes Antigravity's bootstrap log destinations to the null device.

The offline test created a marker in a disposable AppContainer profile through a real Windows console, reopened the profile in a new worker, and verified that another package identity could neither read nor overwrite the marker. Both real provider status commands reported authentication unverified from their fresh profiles. The Antigravity bootstrap reached the browser approval and code-entry instructions in a disposable AppContainer. The Codex feasibility probe previously obtained a device code. Subscription login, token persistence, and Antigravity's authenticated catalog require the account-holder steps above.

If Antigravity's supported terminal flow cannot persist a login or return its catalog under the AppContainer, use an approved dedicated Windows VM to test the ordinary vendor sign-in and Git with a separate Windows account. Keep host filesystem, credential and clipboard sharing disabled. A VM alone does not satisfy AgentBridge's current AppContainer gate. [Windows Sandbox isolation and sharing](https://learn.microsoft.com/en-us/windows/security/application-security/application-isolation/windows-sandbox/windows-sandbox-configure-using-wsb-file)

Production runtime integration remains gated on verified account persistence for both CLIs. The auth helper cannot start autonomous work. The dashboard remains fail-closed, and no live inference ran.

Verification passed for all 63 offline Python tests, including the new Windows profile test. The filesystem and Job Object probe, all four frontend tests, TypeScript checking, and the production build also passed.

## Production integration criteria

1. Use trusted Git to create pinned, disposable snapshots and keep the origin and its Git metadata outside the worker. Revalidate exported paths and content after the job stops, and use the host to produce a canonical diff for independent review and controlled checkpoints. The probe validates one fixed regular file. Production transport must handle a deterministic manifest, deletions, file sizes, path aliases, reparse points, hardlinks and comparison against the pinned commit.
2. Give the isolated process read/execute on explicitly staged tools, runtime libraries and verifier inputs. Limit write access to that run's disposable project and scratch space. Provider state needs a separate scoped permission boundary from project subprocesses. Verify both CLI sandboxes in the job, including nested process creation and cancellation.
3. Keep job control, authorization, global invocation counts and the authoritative result journal owned by trusted code. An agent or verifier with the same package SID can write any journal files granted to that SID. Any worker transport needs bounded, validated messages and no generic host command or filesystem access. The live engine must still enforce the actual worker token.
4. Use zero network capabilities for offline probes. The only candidate capability for provider connections is `internetClient`. It allows public outbound access and does not enforce a provider-domain allowlist. Validate egress under the machine's existing policy before enabling live execution.

On the desktop, use **Dry run** for AUTONOMOUS. For further isolation evaluation, run the no-model probe on an approved disposable Windows environment with an ordinary user account. A VM or a provider's own sandbox alone does not satisfy AgentBridge's AppContainer requirement.

## Reproduce

From the repo after web setup, start the dashboard with `.\start-web.ps1`. In **Workspace**, select **AUTONOMOUS** and check **Execution**. The desktop readiness state should show that an isolated worker is unavailable.

```powershell
.\.venv-web\Scripts\python.exe -B .\isolation_probe.py
.\.venv-web\Scripts\python.exe -B .\isolation_probe.py --check-tools
.\.venv-web\Scripts\python.exe -B .\isolation_probe.py --check-tools --internet-client
.\.venv-web\Scripts\python.exe -B .\isolation_probe.py --check-tools --internet-client --device-auth
.\.venv-web\Scripts\python.exe -m unittest -v
Push-Location .\web
npm.cmd test
npm.cmd run typecheck
npm.cmd run build
Pop-Location
```

`--check-tools` uses Git and the two CLI executables found on PATH. It stages temporary copies of the provider binaries and exercises both the host-managed snapshot and in-container Git diagnostics. `--internet-client` adds anonymous TLS checks and, with `--check-tools`, a model catalog lookup from an empty Antigravity home. `--device-auth` additionally requests and then abandons an unapproved Codex device code. A probe PASS covers the isolation and, when selected, snapshot assertions. The authentication diagnostics do not enable live execution.
