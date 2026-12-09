# AgentBridge v0.4.1 Windows isolation feasibility

The Windows sandbox passed the disposable filesystem, child-process and cancellation tests. Live AUTONOMOUS remains unavailable from the normal localhost dashboard. The current Git workflow failed under the tested permissions, and isolated sign-in for both providers remains unverified. The probe never launches an AgentBridge run or makes a model call.

## What the existing code requires

- `bridge_autonomous.py` checks the live process token before model discovery and rechecks it before restoring a saved session. It owns task ordering, structured results, checkpoints, and cumulative invocation accounting.
- `bridge_adapters.py` starts Antigravity with its terminal sandbox and Codex with a read-only sandbox. Both use the current account's CLI configuration by default. The existing process cancellation relies on process-tree termination on Windows.
- `control_center/execution.py` starts a detached Python worker with the dashboard's security context. The server and execution manager check readiness before accepting live starts or resumes. The engine independently checks its effective token. The disposable probe is separate from all three entry points.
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
| Git and worktrees | Git started and reported its version. The standalone fixture failed to initialize and could not commit or report status with these ACLs. Git reported denial when trying to inspect the host temp directory. The linked checkout could not resolve its Git directory in the separate denied fixture. |
| Antigravity | The staged `agy.exe --version` succeeded. Its agent mode, nested terminal sandbox and Google account sign-in were outside this probe. |
| Codex | The staged `codex.exe --version` succeeded. `codex login status` with an empty, explicitly scoped `CODEX_HOME` reported `Not logged in`. The reviewer sandbox and an authenticated provider session remain unverified. |
| Network | Both the zero-capability and `internetClient` probes could not connect to an open host loopback listener. With only `internetClient` (`S-1-15-3-1`), anonymous TLS handshakes to `chatgpt.com` and `antigravity.google` succeeded. This tests public HTTPS connectivity to those hosts. Provider API, catalog, OAuth callback, token refresh and employer proxy connectivity need separate validation. |

Google documents shared Antigravity sign-in across desktop surfaces and a manual browser/code flow for remote SSH. Codex supports account sign-in using device authorization when account policy permits it, and local credential storage in either `CODEX_HOME` or the OS credential store. The existing desktop credentials were neither read nor copied. A separately initialized, vendor-supported sign-in for each CLI is a prerequisite. Validate it with a disposable account and container-specific state before granting any provider runtime access. [Antigravity authentication](https://antigravity.google/docs/install/?tab=cli) · [Codex authentication](https://learn.chatgpt.com/docs/auth?surface=cli)

All 62 Python regression tests and all 4 frontend tests passed. TypeScript checking and the production build passed. A localhost application smoke test served the built page, returned the blocked readiness state, and rejected a live submission before creating a job.

## Production integration criteria

1. Provision each run under an approved disposable location where Git can resolve its parents without access to unrelated data. Stage a self-contained repository with its own Git metadata. Use a host-side snapshot and validated export of approved changes so linked worktree metadata in the owner repository can remain outside the sandbox.
2. Give the isolated process read/execute on explicitly staged tools, runtime libraries and verifier inputs. Limit write access to that run's disposable project and scratch space. Provider state needs a separate scoped permission boundary from project subprocesses. Verify both CLI sandboxes in the job, including nested process creation and cancellation.
3. Keep job control, authorization, global invocation counts and the authoritative result journal owned by trusted code. An agent or verifier with the same package SID can write any journal files granted to that SID. Any worker transport needs bounded, validated messages and no generic host command or filesystem access. The live engine must still enforce the actual worker token.
4. Use zero network capabilities for offline probes. The only candidate capability for provider connections is `internetClient`. It allows public outbound access and does not enforce a provider-domain allowlist. Validate egress under the machine's existing policy before enabling live execution.

On the desktop, use **Dry run** for AUTONOMOUS. For further isolation evaluation, run the no-model probe on an approved disposable Windows environment with an ordinary user account. A VM or a provider's own sandbox alone does not satisfy AgentBridge's AppContainer requirement.

## Reproduce

From the repo after web setup, start the dashboard with `.\start-web.ps1`. In **Workspace**, select **AUTONOMOUS** and check **Execution**. The desktop readiness state should show that an isolated worker is unavailable.

```powershell
.\.venv-web\Scripts\python.exe -B .\isolation_probe.py
.\.venv-web\Scripts\python.exe -B .\isolation_probe.py --check-tools
.\.venv-web\Scripts\python.exe -B .\isolation_probe.py --internet-client
.\.venv-web\Scripts\python.exe -m unittest -v
Push-Location .\web
npm.cmd test
npm.cmd run typecheck
npm.cmd run build
Pop-Location
```

`--check-tools` uses Git and the two CLI executables found on PATH for metadata checks only, and stages temporary copies of the two provider binaries. `--internet-client` is optional and only performs the two anonymous TLS handshakes. A probe PASS refers to its boundary checks. The tool and TLS diagnostics are reported separately and do not make the dashboard ready.
