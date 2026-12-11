"""Host-owned snapshot contents and validation for isolated autonomous tasks."""

from hashlib import sha256
import re
import stat
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from unicodedata import normalize

from bridge_projects import is_private, relative_path, require, safe_path


MAX_FILE = 8 * 1024 * 1024
MAX_TOTAL = 32 * 1024 * 1024
MAX_ENTRIES = 4096


def snapshot_path(name):
    relative_path(name)
    require(name == normalize("NFC", name) and len(name) <= 240 and not is_private(name)
            and not any(re.search(r"~\d+(?:\.|$)", part) for part in name.split("/")),
            "unsafe_snapshot", "A snapshot path is private, ambiguous or too long.")
    return name


def ancestors(name):
    parts = name.split("/")
    return ("/".join(parts[:i]) for i in range(1, len(parts)))


def unique_names(names):
    seen = {}
    for name in names:
        for prefix in (*ancestors(name), name):
            folded = prefix.casefold()
            require(seen.setdefault(folded, prefix) == prefix, "unsafe_snapshot",
                    "The snapshot has a case-insensitive path collision.")


def read_regular(path, available):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1
            and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
            "unsafe_snapshot", "The snapshot contains a hardlink, reparse point or special file.")
    limit = min(available, MAX_FILE)
    require(info.st_size <= limit, "snapshot_limit", "The snapshot exceeded its file or byte allowance.")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    require(len(data) == info.st_size, "unsafe_snapshot", "A snapshot file changed while reading it.")
    return data


def export_worktree(engineering):
    engineering.assert_repository()
    data = engineering.git.run(engineering.root, "ls-files", "--cached", "--others", "-z")
    names = sorted({name.decode("utf-8") for name in data.split(b"\0") if name})
    files = {}
    remaining = MAX_TOTAL
    for name in names:
        if not engineering.project.allows(name):
            continue
        snapshot_path(name)
        path = engineering.root / name
        safe_path(path)
        try:
            content = read_regular(path, remaining)
        except FileNotFoundError:
            continue  # tracked deletion from a previous round
        files[name] = content
        remaining -= len(content)
        require(len(files) <= MAX_ENTRIES, "snapshot_limit", "The snapshot has too many files.")
    unique_names(files)
    engineering.assert_repository()
    return files


def directory_set(files, working_directories):
    return {prefix for name in files for prefix in ancestors(name)} | {
        prefix for name in working_directories if name != "." for prefix in (*ancestors(name), name)
    }


def materialize(root, files, working_directories=()):
    directories = directory_set(files, working_directories)
    require(len(directories) + len(files) <= MAX_ENTRIES, "snapshot_limit", "The snapshot has too many entries.")
    unique_names(directories | files.keys())
    for name in sorted(directories):
        snapshot_path(name)
        (root / name).mkdir(parents=True, exist_ok=True)
    for name, content in sorted(files.items()):
        (root / name).write_bytes(content)


def collect(root, working_directories=()):
    safe_path(root)
    require(root.is_dir(), "unsafe_snapshot", "The snapshot root was removed.")
    files = {}
    dirs = set()
    pending = [root]
    remaining = MAX_TOTAL
    visited = 0
    while pending:
        parent = pending.pop()
        for path in parent.iterdir():
            visited += 1
            require(visited <= MAX_ENTRIES, "snapshot_limit", "The snapshot has too many entries.")
            name = snapshot_path(path.relative_to(root).as_posix())
            info = path.lstat()
            require(not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
                    "unsafe_snapshot", "The snapshot contains a reparse point.")
            if stat.S_ISDIR(info.st_mode):
                dirs.add(name)
                pending.append(path)
            else:
                content = read_regular(path, remaining)
                files[name] = content
                remaining -= len(content)
    unique_names(files.keys() | dirs)
    require(dirs <= directory_set(files, working_directories),
            "out_of_scope", "The snapshot contains unexpected empty directories.")
    return dict(sorted(files.items()))


def manifest(files):
    return [{"path": name, "size": len(content), "sha256": sha256(content).hexdigest()}
            for name, content in sorted(files.items())]


class ProjectSnapshot:
    """Capture the authorized host files and record the resulting manifest."""

    def __init__(self, engineering):
        self.engineering = engineering
        self.files = export_worktree(engineering)
        self.directories = tuple(sorted(directory_set(self.files, engineering.project.working_directories)))
        self.identifier = uuid4().hex

    def record(self, source, *, writable):
        after = collect(source, self.directories)
        self.engineering.history.write(f"snapshot-{self.identifier}.json", {
            "commit": self.engineering.worktree_head or self.engineering.head,
            "input": manifest(self.files), "output": manifest(after), "writable": writable,
        })
        return after

    def accept(self, after):
        apply_changes(self.engineering, self.files, after, self.identifier)


def apply_changes(engineering, before, after, snapshot_id):
    unique_names(before.keys() | after.keys())
    changes = sorted(name for name in before.keys() | after.keys() if before.get(name) != after.get(name))
    require(all(engineering.allows(name) for name in changes), "out_of_scope",
            "The isolated process added, modified or deleted a path outside this task's scope.")
    require(export_worktree(engineering) == before, "snapshot_changed",
            "The protected worktree changed while its isolated snapshot was running.")
    for name in changes:
        path = engineering.root / name
        safe_path(path)
        require(not path.exists() or name in before, "snapshot_changed",
                "The isolated snapshot conflicts with an existing protected path.")
    # File-to-directory transitions need an explicit owner change to avoid replacing a directory tree.
    require(not any(name in before and name not in after for name in directory_set(after, ())),
            "unsafe_snapshot", "Replacing a file with a directory is unsupported.")
    if changes:
        with TemporaryDirectory(prefix="AgentBridgeDiff-") as folder:
            root = Path(folder)
            for label, files in (("before", before), ("after", after)):
                (root / label).mkdir()
                materialize(root / label, {name: files[name] for name in changes if name in files})
            diff = engineering.git.run(root, "diff", "--no-index", "--no-renames", "--no-ext-diff", "--no-textconv",
                                       "--binary", "--full-index", "--", "before", "after", codes=(1,))
        engineering.history.write_text(f"snapshot-{snapshot_id}.patch", diff.decode("utf-8", errors="backslashreplace"))
    require(export_worktree(engineering) == before, "snapshot_changed",
            "The protected worktree changed before accepting the validated snapshot.")
    applied = []
    try:
        for name in changes:
            path = engineering.root / name
            applied.append(name)
            if name not in after:
                path.unlink()
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(after[name])
    except OSError:
        for name in reversed(applied):
            path = engineering.root / name
            if name in before:
                path.write_bytes(before[name])
            else:
                path.unlink(missing_ok=True)
        raise
    return changes
