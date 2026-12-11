"""Owner-configured projects, local Git isolation, and verification."""

from contextlib import contextmanager
from dataclasses import dataclass
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat

from bridge_adapters import child_env, run_process
from bridge_lock import Lease


DEVELOP_LIMITATION = (
    "Antigravity runs in accept-edits mode with its terminal sandbox. The worktree "
    "isolates Git changes. The CLI does not establish an OS write boundary for "
    "the worktree or the allowed paths. AgentBridge checks the resulting Git state."
)
AUDIT_LIMITATION = "Codex uses a read-only shell sandbox. Configured paths bound the supplied context."
PRIVATE_NAMES = re.compile(
    r"(^\.env(?:\.|$)|^\.(?:git-credentials|netrc|npmrc|pypirc)$|"
    r"^(?:auth|credentials|secrets)\.json$|^id_(?:rsa|dsa|ecdsa|ed25519)$|\.(?:pem|key|pfx|p12)$)",
    re.I,
)
SHELL_VERIFIERS = {"cmd", "powershell", "pwsh", "bash", "sh", "zsh", "fish", "wscript", "cscript",
                   "mshta", "rundll32", "regsvr32", "wsl", "env", "busybox", "script", "ssh", "schtasks", "git"}
INLINE_FLAGS = {"python": r"^-[bBdEiIOPqRsSuvWxX]*c", "py": r"^-[bBdEiIOPqRsSuvWxX]*c",
                "node": r"^-[ep]", "perl": r"^-[eE]", "ruby": r"^-e", "php": r"^-r"}


class ProjectError(ValueError):
    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind

    @property
    def details(self):
        return {"kind": self.kind, "message": str(self)}


def require(condition, kind, message):
    if not condition:
        raise ProjectError(kind, message)


def relative_path(value, *, directory=False):
    require(isinstance(value, str), "invalid_project", "Project paths must be strings.")
    if directory and value == ".":
        return "."
    core = value.removesuffix("/") if directory else value
    parts = core.split("/")
    require(all(
        part not in ("", ".", "..") and part.casefold() != ".git"
        and not part.endswith((" ", ".")) and not re.search(r'[\\:*?"<>|\x00-\x1f]', part)
        and not re.fullmatch(r"(?:con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³])(?:\..*)?", part, re.I)
        for part in parts
    ), "invalid_path", "Use literal, repository-relative paths with forward slashes.")
    return core


def safe_path(path):
    """Check each existing component without following links or junctions."""
    for part in (*reversed(path.parents), path):
        try:
            info = part.lstat()
        except FileNotFoundError:
            return
        require(
            not stat.S_ISLNK(info.st_mode)
            and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
            "unsafe_filesystem", "A repository or run path contains a link or reparse point."
        )


def is_private(path):
    return any(PRIVATE_NAMES.search(part) for part in PurePosixPath(path).parts)


def validate_verifiers(commands):
    for command in commands:
        executable = Path(command.argv[0]).stem.lower()
        arguments = command.argv[1:]
        eval_flags = ("--eval", "--command", "--encodedcommand", "--exec")
        inline = any(flag.lower().split("=", 1)[0] in eval_flags for flag in arguments)
        short = next((pattern for name, pattern in INLINE_FLAGS.items() if executable.startswith(name)), None)
        require(executable not in SHELL_VERIFIERS and not inline
                and not (short and any(re.match(short, flag) for flag in arguments)),
                "invalid_verification", "Use a native verifier or a local test module. Shells and inline evaluation are disabled.")


@dataclass(frozen=True)
class Verification:
    cwd: str
    argv: tuple[str, ...]
    timeout_seconds: int

    @classmethod
    def load(cls, data, working_directories):
        require(isinstance(data, dict) and set(data) <= {"cwd", "argv", "timeout_seconds"},
                "invalid_project", "Invalid verification command.")
        cwd = relative_path(data.get("cwd", "."), directory=True)
        require(cwd in working_directories, "invalid_project", "Verification cwd must be an authorized working directory.")
        argv = data.get("argv")
        require(isinstance(argv, list) and argv and all(isinstance(arg, str) and "\0" not in arg for arg in argv),
                "invalid_project", "Verification argv must be a non-empty list of strings.")
        exe = Path(os.path.expandvars(argv[0]))
        require(exe.is_absolute() and (os.name != "nt" or exe.suffix.lower() == ".exe"),
                "invalid_project", "Verification executables must be absolute native executable paths.")
        timeout = data.get("timeout_seconds", 120)
        require(type(timeout) is int and 0 < timeout <= 86400,
                "invalid_project", "Verification timeout must be between 1 and 86400 seconds.")
        return cls(cwd, (str(exe), *argv[1:]), timeout)


@dataclass(frozen=True)
class Project:
    name: str
    repository: Path
    working_directories: tuple[str, ...]
    allowed_paths: tuple[str, ...]
    verification: tuple[Verification, ...]
    instructions: str
    antigravity_model: str | None
    codex_model: str | None
    codex_reasoning_effort: str | None

    @classmethod
    def load(cls, path, name, mode):
        projects = json.loads(path.read_text(encoding="utf-8-sig"))
        require(isinstance(projects, dict) and isinstance(projects.get(name), dict),
                "invalid_project", "Select a named project from the project configuration.")
        return cls.from_dict(name, projects[name], mode)

    @classmethod
    def from_dict(cls, name, item, mode):
        fields = set(cls.__dataclass_fields__) - {"name"}
        required = {"repository", "working_directories", "allowed_paths", "verification", "instructions"}
        require(required <= item.keys() <= fields, "invalid_project", "Invalid project configuration fields.")
        require(all(isinstance(item[key], list) for key in ("working_directories", "allowed_paths", "verification"))
                and isinstance(item["repository"], str) and isinstance(item["instructions"], str),
                "invalid_project", "Invalid project configuration values.")
        repository = Path(os.path.expandvars(item["repository"]))
        require(repository.is_absolute() and ".." not in repository.parts,
                "invalid_project", "The repository must be an absolute path without parent traversal.")
        safe_path(repository)
        directories = tuple(relative_path(value, directory=True) for value in item["working_directories"])
        allowed = tuple(
            relative_path(value, directory=isinstance(value, str) and value.endswith("/"))
            + ("/" if value.endswith("/") else "") for value in item["allowed_paths"]
        )
        require(directories and allowed and not any(is_private(path) for path in allowed),
                "invalid_project", "Configure working directories and allowed source paths without credential paths.")
        for directory in directories:
            candidate = repository / directory
            safe_path(candidate)
            require(candidate.is_dir(), "invalid_project", "An authorized working directory does not exist.")
        verification = tuple(Verification.load(command, directories) for command in item["verification"])
        require(mode not in ("develop", "autonomous") or verification, "invalid_project",
                "DEVELOP requires at least one explicitly configured verification command.")
        return cls(name, repository, directories, allowed, verification, item["instructions"],
                   item.get("antigravity_model"), item.get("codex_model"), item.get("codex_reasoning_effort"))

    def allows(self, path):
        return not is_private(path) and any(
            path.startswith(allowed) if allowed.endswith("/") else path == allowed
            for allowed in self.allowed_paths
        )

    def snapshot(self):
        return {
            "name": self.name, "repository": str(self.repository),
            "working_directories": list(self.working_directories), "allowed_paths": list(self.allowed_paths),
            "verification": [dict(cwd=cmd.cwd, argv=list(cmd.argv), timeout_seconds=cmd.timeout_seconds)
                             for cmd in self.verification],
            "instructions": self.instructions,
        }


def find_git(explicit=None):
    fallback = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git/cmd/git.exe"
    path = Path(os.path.expandvars(explicit)) if explicit else Path(shutil.which("git") or fallback)
    require(path.is_absolute() and path.is_file() and (os.name != "nt" or path.suffix.lower() == ".exe"),
            "git_unavailable", "Git is unavailable. Set --git-executable to its absolute executable path.")
    return path


class Git:
    def __init__(self, executable):
        self.executable = str(executable)
        self.autocrlf = {}
        self.env = child_env() | {
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0",
            "GIT_LITERAL_PATHSPECS": "1",
        }

    def read_autocrlf(self, root):
        # Reuse checkout normalization without enabling other system or user Git settings.
        result, stdout, _ = run_process(
            [self.executable, "config", "--null", "--type=bool-or-str", "--get", "core.autocrlf"],
            root, 120, env=child_env() | {"GIT_TERMINAL_PROMPT": "0"},
        )
        if result.error:
            raise ProjectError(result.error["kind"], "Git could not read the checkout's line-ending setting.")
        if result.exit_code == 1 and not stdout:
            return None
        setting = stdout.lower()
        require(result.exit_code == 0 and setting in (b"true\0", b"false\0", b"input\0"),
                "unsafe_git_configuration", "Git reported an invalid core.autocrlf setting.")
        return setting[:-1].decode("ascii")

    def run(self, cwd, *args, codes=(0,)):
        autocrlf = self.autocrlf.get(cwd)
        normalization = ["-c", f"core.autocrlf={autocrlf}"] if autocrlf is not None else []
        result, stdout, _ = run_process([
            self.executable, "--no-optional-locks", "-c", "core.hooksPath=/dev/null",
            "-c", "core.fsmonitor=false", "-c", "core.quotePath=true",
            "-c", "core.ignoreStat=false", "-c", "maintenance.auto=false", "-c", "gc.auto=0",
            *normalization, *args,
        ], cwd, 120, env=self.env)
        if result.error:
            raise ProjectError(result.error["kind"], f"Git {args[0]} did not complete.")
        require(result.exit_code in codes, "git_failed", f"Git {args[0]} failed (exit {result.exit_code}).")
        return stdout

    def text(self, cwd, *args):
        return self.run(cwd, *args).decode("utf-8").strip()

    def verify_root(self, root):
        safe_path(root)
        safe_path(root / ".git")
        if (root / ".git").is_dir():
            safe_path(root / ".git" / "config")
        require(Path(self.text(root, "rev-parse", "--show-toplevel")) == root,
                "invalid_repository", "The configured directory must be the Git working tree root.")
        common = Path(self.text(root, "rev-parse", "--path-format=absolute", "--git-common-dir"))
        require(common.is_absolute(), "invalid_repository", "Git did not report an absolute common directory.")
        safe_path(common / "config")
        git_dir = Path(self.text(root, "rev-parse", "--absolute-git-dir"))
        require(git_dir.is_absolute(), "invalid_repository", "Git did not report an absolute metadata directory.")
        safe_path(git_dir / "index")
        # Local filters can execute external commands when Git reads or checks out source.
        require(not self.run(root, "config", "--name-only", "--get-regexp", r"^filter\.", codes=(0, 1)),
                "unsafe_git_configuration", "This repository defines Git filters. Use a disposable repository without filters.")
        if root not in self.autocrlf:
            self.autocrlf[root] = self.read_autocrlf(root)
        return common

    def check_index(self, root):
        for item in self.run(root, "ls-files", "--stage", "-z").split(b"\0"):
            if not item:
                continue
            metadata, path = item.split(b"\t", 1)
            relative_path(path.decode("utf-8"))
            require(metadata.split()[0] in (b"100644", b"100755"),
                    "unsupported_index", "Git links, submodules and unusual index entries are unsupported.")
        require(all(item[:1] == b"H" for item in self.run(root, "ls-files", "-v", "-z").split(b"\0") if item),
                "unsupported_index", "The Git index contains hidden, sparse or unresolved entries.")

    def clean(self, root):
        return not self.run(root, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames")


def raise_walk_error(error):
    raise error


def inspect_files(root, *, check_private=True):
    """Reject reparse points, nested Git metadata, hard links and known credential files."""
    safe_path(root)
    for directory, subdirs, files in os.walk(root, onerror=raise_walk_error):
        for name in subdirs + files:
            path = Path(directory) / name
            if path == root / ".git":
                safe_path(path)
                if name in subdirs:
                    subdirs.remove(name)
                continue
            require(name.casefold() != ".git", "unsafe_filesystem", "Nested Git metadata is unsupported.")
            info = path.lstat()
            require(not stat.S_ISLNK(info.st_mode)
                    and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                    and (stat.S_ISDIR(info.st_mode) or (stat.S_ISREG(info.st_mode) and info.st_nlink == 1)),
                    "unsafe_filesystem", "The working tree contains a link, reparse point or special file.")
            require(not check_private or not is_private(path.relative_to(root).as_posix()),
                    "private_path", "The working tree contains a known credential-file path.")


class EngineeringRun:
    def __init__(self, project, mode, git, history, worktree_parent, base_ref=None):
        self.project = project
        self.mode = mode
        self.git = git
        self.history = history
        self.parent = worktree_parent
        self.base_ref = base_ref
        self.root = project.repository
        self.baseline = None
        self.head = None
        self.branch = None
        self.common = None
        self.worktree_head = None
        self.task_paths = None
        self.target_ref = None
        self.verification_runner = None

    @property
    def cwd(self):
        path = self.root / self.project.working_directories[0]
        safe_path(path)
        require(path.is_dir(), "invalid_project", "The authorized working directory is missing.")
        return path

    @contextmanager
    def session(self, dry_run=False, *, before_checkout=None, resume=None, check_reviewed_worktree=None):
        target = self.project.repository
        self.common = self.git.verify_root(target)
        self.git.check_index(target)
        self.head = self.git.text(target, "rev-parse", "--verify", "HEAD^{commit}")
        self.target_ref = self.git.run(target, "symbolic-ref", "-q", "HEAD", codes=(0, 1))
        self.baseline = self.git.text(target, "rev-parse", "--verify", "--end-of-options",
                                      self.base_ref + "^{commit}") if self.base_ref else self.head
        if resume is None:
            self.history.write("project.json", {
                **self.project.snapshot(), "mode": self.mode, "starting_commit": self.head,
                "diff_base": self.baseline, "worktree": None,
            })
        if self.mode == "audit":
            inspect_files(target)
            yield
            return
        require(not (self.parent.is_relative_to(target) or target.is_relative_to(self.parent)),
                "invalid_project", "The development target and worktree storage must be separate.")
        inspect_files(target, check_private=self.mode == "autonomous")
        require(self.git.clean(target), "dirty_repository", "The target repository is dirty.")
        if dry_run:
            yield
            return
        legacy_lock = self.common / "agentbridge-develop.lock"
        lock = self.common / "agentbridge-develop.lease"
        safe_path(lock)
        require(not legacy_lock.exists(), "repository_locked", "A legacy development lock is present.")
        with Lease(lock) as acquired:
            require(acquired, "repository_locked", "Another development run holds the repository lock.")
            self.check_target()
            entries = self.git.run(target, "ls-tree", "-r", "-z", self.baseline)
            require(all(not is_private(entry.split(b"\t", 1)[1].decode("utf-8"))
                        for entry in entries.split(b"\0") if entry),
                    "private_path", "The baseline contains a known credential-file path.")
            if before_checkout is not None and before_checkout() is False:
                yield
                return
            self.branch = "agentbridge/" + self.history.path.name
            self.root = self.parent / self.history.path.name
            safe_path(self.root)
            if resume is not None:
                require(self.head == resume["starting_commit"], "target_changed", "The original repository changed since authorization.")
            if resume is not None and (self.root.exists() or self.head != resume["checkpoint"]
                                       or any(call["task"] for call in resume["calls"])):
                self.worktree_head = self.baseline = resume["checkpoint"]
                self.assert_repository()
                inspect_files(self.root)
                if check_reviewed_worktree:
                    check_reviewed_worktree()
                else:
                    require(self.git.clean(self.root) and not self.git.run(self.root, "ls-files", "--others", "-z"),
                            "resume_dirty", "The preserved worktree contains changes after its last recorded checkpoint.")
                yield
                return
            self.parent.mkdir(parents=True, exist_ok=True)
            self.history.write("project.json", {
                **self.project.snapshot(), "mode": self.mode, "starting_commit": self.head,
                "diff_base": self.baseline, "worktree": str(self.root), "branch": self.branch,
            })
            self.git.run(target, "worktree", "add", "-b", self.branch, str(self.root), self.baseline)
            self.history.event("worktree_created", worktree=str(self.root), branch=self.branch, baseline=self.baseline)
            self.history.show(f"Worktree: {self.root}\nBranch: {self.branch}")
            self.assert_repository()
            yield

    def check_target(self):
        target = self.project.repository
        inspect_files(target, check_private=False)
        require(self.git.verify_root(target) == self.common
                and self.git.text(target, "rev-parse", "--verify", "HEAD^{commit}") == self.head
                and self.git.run(target, "symbolic-ref", "-q", "HEAD", codes=(0, 1)) == self.target_ref
                and self.git.clean(target), "target_changed", "The original repository changed during this run.")

    def allows(self, path):
        return self.project.allows(path) and (self.task_paths is None or path in self.task_paths)

    def check_recorded_worktree(self, recorded_label, check_label, *, require_changes=False):
        inventory_path = self.history.path / f"changes-{recorded_label}.json"
        patch = self.history.path / f"diff-{recorded_label}.patch"
        safe_path(inventory_path)
        safe_path(patch)
        require(inventory_path.is_file() and patch.is_file(), "continuation_unavailable",
                "The recorded diff and inventory are required.")
        evidence = json.loads(inventory_path.read_text(encoding="utf-8"))
        require(not require_changes or bool(evidence), "continuation_unavailable", "The reviewed worktree must contain edits.")
        expected = {item["path"]: item["kinds"] for item in evidence if item["allowed"]}
        inventory, diff = self.capture(check_label)
        require(len(expected) == len(evidence) and inventory == expected and diff == patch.read_bytes().decode("utf-8"),
                "reviewed_worktree_changed", "The worktree differs from the recorded snapshot.")

    def assert_repository(self):
        require(self.git.verify_root(self.root) == self.common
                and self.git.text(self.root, "rev-parse", "--verify", "HEAD^{commit}") == (self.worktree_head or self.head),
                "repository_changed", "The repository identity or HEAD changed during this run.")
        if self.mode != "audit":
            require(self.git.text(self.root, "symbolic-ref", "HEAD") == "refs/heads/" + self.branch,
                    "repository_changed", "The development worktree changed branches.")
            self.check_target()
        self.git.check_index(self.root)

    def capture(self, label):
        inspect_files(self.root)
        self.assert_repository()
        options = ("--no-renames", "--no-ext-diff", "--no-textconv")
        staged = self.git.run(self.root, "diff", *options, "--cached", "--name-only", "-z", self.worktree_head or self.head, "--")
        tracked = self.git.run(self.root, "diff", *options, "--name-only", "-z", self.baseline, "--")
        untracked = self.git.run(self.root, "ls-files", "--others", "-z")
        inventory = {}
        for kind, output in (("tracked", tracked), ("untracked", untracked), ("staged", staged)):
            for value in output.split(b"\0"):
                if value:
                    path = relative_path(value.decode("utf-8"))
                    inventory.setdefault(path, []).append(kind)
        self.history.write(f"changes-{label}.json", [
            {"path": path, "kinds": kinds, "allowed": self.allows(path)}
            for path, kinds in sorted(inventory.items())
        ])
        allowed = [path for path in sorted(inventory) if self.allows(path)]
        diff = bytearray()
        staged_diff = bytearray()
        for path in allowed:
            flags = (*options, "--binary", "--full-index")
            if "tracked" in inventory[path]:
                diff.extend(self.git.run(self.root, "diff", *flags, self.baseline, "--", path))
            if "untracked" in inventory[path]:
                diff.extend(self.git.run(self.root, "diff", "--no-index", *flags, "--", "/dev/null", path, codes=(0, 1)))
            if "staged" in inventory[path]:
                staged_diff.extend(self.git.run(self.root, "diff", *flags, "--cached", self.worktree_head or self.head, "--", path))
        text = diff.decode("utf-8", errors="backslashreplace")
        self.history.write_text(f"diff-{label}.patch", text)
        if staged_diff:
            self.history.write_text(f"staged-diff-{label}.patch", staged_diff.decode("utf-8", errors="backslashreplace"))
        if self.mode != "audit":
            require(len(allowed) == len(inventory), "out_of_scope", "The worktree contains unauthorized changes.")
            require(not staged, "unexpected_index", "The agent or verification command staged changes.")
        return inventory, text

    def source_context(self, inventory):
        candidates = sorted(inventory)
        if self.mode == "audit" and not candidates:
            candidates = [value.decode("utf-8") for value in
                          self.git.run(self.root, "ls-files", "-z").split(b"\0") if value]
        files = {}
        remaining = 48_000
        for candidate in candidates:
            if not self.project.allows(candidate):
                continue
            path = self.root / candidate
            safe_path(path)
            if path.is_file():
                with path.open("rb") as stream:
                    content = stream.read(min(remaining, 12_000) + 1)
                if len(content) <= min(remaining, 12_000) and b"\0" not in content:
                    try:
                        files[candidate] = content.decode("utf-8")
                    except UnicodeError:
                        continue
                    remaining -= len(content)
            if remaining == 0:
                break
        return files

    def verify(self, cycle, snapshot, *, label=None, selected=None, event_fields=None):
        results = []
        label = str(cycle) if label is None else label
        event_fields = {} if event_fields is None else event_fields
        selected = range(1, len(self.project.verification) + 1) if selected is None else selected
        for index in selected:
            command = self.project.verification[index - 1]
            cwd = self.root / command.cwd
            safe_path(cwd)
            self.history.show(f"[verification] Running configured command {index} in {command.cwd}")
            self.history.event("verification_started", cycle=cycle, command=index, cwd=command.cwd, **event_fields)
            if self.verification_runner is None:
                result, stdout, stderr = run_process(command.argv, cwd, command.timeout_seconds)
            else:
                result, stdout, stderr = self.verification_runner(self, command)
            record = {
                "argv": list(command.argv), "cwd": command.cwd, "exit_code": result.exit_code,
                "duration_seconds": result.duration_seconds, "error": result.error,
                "stdout": stdout.decode("utf-8", errors="backslashreplace"),
                "stderr": stderr.decode("utf-8", errors="backslashreplace"),
            }
            results.append(record)
            self.history.write(f"verification-{label}.json", results)
            self.history.event("verification_finished", cycle=cycle, command=index, exit_code=result.exit_code, **event_fields)
            if result.error and result.error["kind"] == "cancelled":
                raise ProjectError("cancelled", "The owner cancelled verification.")
            require(self.capture(f"{label}-verify-{index}") == snapshot,
                    "verification_changed_files", "A verification command changed the reviewed worktree.")
            require(not result.error and result.exit_code == 0,
                    "verification_failed", f"Configured verification command {index} failed.")
        return results

    def checkpoint(self, task_id, label, snapshot):
        require(self.capture(label + "-checkpoint") == snapshot and bool(snapshot[0]),
                "checkpoint_changed", "The verified and reviewed changes shifted before checkpointing.")
        paths = sorted(snapshot[0])
        self.git.run(self.root, "add", "-f", "--", *paths)
        self.git.run(self.root, "-c", "user.name=AgentBridge", "-c", "user.email=agentbridge@local.invalid",
                     "commit", "--no-gpg-sign", "-m", f"AgentBridge task {task_id}")
        commit = self.git.text(self.root, "rev-parse", "--verify", "HEAD^{commit}")
        require(self.git.text(self.root, "rev-parse", "HEAD^") == (self.worktree_head or self.head),
                "checkpoint_changed", "The checkpoint parent differs from the reviewed baseline.")
        self.worktree_head = self.baseline = commit
        self.assert_repository()
        require(self.git.clean(self.root) and not self.git.run(self.root, "ls-files", "--others", "-z"),
                "checkpoint_changed", "The worktree changed while recording the checkpoint.")
        return commit
