"""Private configuration, validated projects, and read-only history views."""

from argparse import Namespace
from dataclasses import asdict
import json
from pathlib import Path
import re
from threading import RLock
from uuid import uuid4

from agentbridge import AGENTS, DISCUSSION_RECIPIENTS, History, resolve_config
from bridge_adapters import TOKEN_FIELDS
from bridge_assisted import prepare_assisted
from bridge_autonomous import ProjectMemory, prepare_autonomous
from bridge_collaborate import prepare_collaboration
from bridge_lock import replace_local_file
from bridge_projects import Git, Project, find_git, relative_path, safe_path, validate_verifiers


RUN_ID = re.compile(r"\d{8}T\d{6}Z-[a-f0-9]{32}")
LABEL = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}")
ARTIFACT = re.compile(
    r"(?:assignment|config|result|project|acceptance|session|team|"
    r"(?:review|verification)-(?:turn-[1-9][0-9]*(?:-edits)?|[a-z][a-z0-9-]{0,23}-[1-9][0-9]?|[1-9][0-9]?|objective)|"
    r"(?:0[1-9]|[1-9][0-9]+)-(?:antigravity|codex)|changes-[a-z0-9-]{1,70})\.json|"
    r"(?:staged-)?diff-[a-z0-9-]{1,70}\.patch|snapshot-[a-f0-9]{32}\.(?:json|patch)|events\.jsonl"
)


def read_json(path, default=None):
    safe_path(path)
    if not path.is_file():
        return default
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path, value):
    safe_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        pending.write_bytes((json.dumps(value, indent=2) + "\n").encode("utf-8"))
        replace_local_file(pending, path)
    finally:
        pending.unlink(missing_ok=True)


class Projects:
    def __init__(self, root):
        self.root = root
        self.private = root / ".agentbridge-web"
        self.lock = RLock()

    def settings(self):
        default = read_json(self.root / "config.json")
        return read_json(self.private / "settings.json", {
            "engine": default, "history_folder": "", "worktree_folder": "",
        })

    def set_settings(self, settings):
        if set(settings) != {"engine", "history_folder", "worktree_folder"}:
            raise ValueError("Invalid settings fields.")
        if History.redact(settings) != settings:
            raise ValueError("Remove credentials from the dashboard settings.")
        config = resolve_config(settings["engine"], Namespace())
        for agent, expected in (("antigravity", "agy.exe"), ("codex", "codex.exe")):
            if Path(getattr(config, agent + "_executable")).name.lower() != expected:
                raise ValueError("Configure the Antigravity and Codex native executables.")
        self.locations(settings)
        with self.lock:
            write_json(self.private / "settings.json", settings)
        return settings

    def locations(self, settings):
        locations = []
        for parent, key in (("runs", "history_folder"), ("worktrees", "worktree_folder")):
            suffix = settings[key]
            if not isinstance(suffix, str) or (suffix and not LABEL.fullmatch(suffix)):
                raise ValueError("Storage subfolder names may contain letters, numbers, hyphens and underscores.")
            path = self.root / parent / (relative_path(suffix) if suffix else "")
            safe_path(path)
            locations.append(path)
        return tuple(locations)

    def list(self):
        return read_json(self.root / "projects.local.json", {})

    def validate(self, name, data, mode, *, probe=True, engine=None):
        if not LABEL.fullmatch(name) or not isinstance(data, dict):
            raise ValueError("Invalid project name or configuration.")
        if History.redact(data) != data:
            raise ValueError("Remove credentials from the project configuration.")
        project = Project.from_dict(name, data, mode)
        resolve_config(self.settings()["engine"] if engine is None else engine, Namespace(), project)
        validate_verifiers(project.verification)
        if probe:
            git = Git(find_git())
            git.verify_root(project.repository)
            git.check_index(project.repository)
        return project

    def save(self, name, data):
        self.validate(name, data, "audit")
        with self.lock:
            entries = self.list()
            entries[name] = data
            write_json(self.root / "projects.local.json", entries)
        return data

    def memory(self, name):
        item = self.list().get(name)
        if not isinstance(item, dict):
            raise KeyError(name)
        return ProjectMemory(self.root, self.validate(name, item, "audit", probe=False))

    def prepare(self, submission, *, advisory=None):
        if History.redact(submission["assignment"]) != submission["assignment"]:
            raise ValueError("Remove credentials from the assignment.")
        settings = self.settings()
        project = item = None
        name = submission.get("project")
        mode = submission["mode"]
        if mode != "discuss":
            item = self.list().get(name)
            if item is None:
                raise ValueError("Select a registered project.")
            project = self.validate(name, item, "develop" if mode in {"assisted", "collaborate"} else mode, probe=False)
        elif name:
            raise ValueError("DISCUSS uses the AgentBridge workspace.")
        options = Namespace(**{key: submission.get(key) for key in (
            "antigravity_model", "codex_model", "codex_reasoning_effort", "max_review_cycles",
        )})
        if advisory is not None:
            if mode != "discuss" or name:
                raise ValueError("Studio discussion cannot open a repository.")
            reference = self.list().get(advisory["project"])
            if reference is not None:
                options = Namespace(**{key: reference.get(key) for key in (
                    "antigravity_model", "codex_model", "codex_reasoning_effort",
                )})
        config = resolve_config(settings["engine"], options, project)
        if mode == "autonomous":
            prepare_autonomous(self.root, project, submission["assignment"], submission.get("criteria"),
                               submission.get("policy"))
        elif mode == "assisted":
            prepare_assisted(project, submission["assignment"], submission.get("criteria"), submission.get("policy"))
        elif mode == "collaborate":
            prepare_collaboration(project, submission["assignment"], submission.get("criteria"))
        if not submission["dry_run"]:
            providers = DISCUSSION_RECIPIENTS[advisory["recipient"]] if advisory else (
                ("codex",) if mode == "audit" else AGENTS)
            executables = [getattr(config, provider + "_executable") for provider in providers]
            if not all(Path(path).is_file() for path in executables):
                raise ValueError("One or more agent executables are unavailable. Check Settings.")
        self.locations(settings)
        payload = submission | {"config": asdict(config), "project_config": item, "settings": settings}
        if advisory is not None:
            payload["studio_discussion"] = advisory
        return payload


class RunHistory:
    def __init__(self, root):
        self.root = root / "runs"

    def directories(self):
        safe_path(self.root)
        if not self.root.is_dir():
            return
        for path in self.root.iterdir():
            try:
                safe_path(path)
                if not path.is_dir():
                    continue
                if RUN_ID.fullmatch(path.name):
                    yield path
                elif LABEL.fullmatch(path.name):
                    for child in path.iterdir():
                        if RUN_ID.fullmatch(child.name):
                            safe_path(child)
                            if child.is_dir():
                                yield child
            except (OSError, ValueError):
                continue

    def locate(self, run_id):
        if not RUN_ID.fullmatch(run_id):
            raise KeyError(run_id)
        for path in self.directories():
            if path.name == run_id:
                return path
        raise KeyError(run_id)

    def artifact(self, folder, name):
        if not ARTIFACT.fullmatch(name):
            raise KeyError(name)
        path = folder / name
        safe_path(path)
        if not path.is_file():
            raise KeyError(name)
        if path.suffix == ".json":
            return History.redact(read_json(path))
        with path.open("rb") as stream:
            data = stream.read(2_000_001)
        text = data[:2_000_000].decode("utf-8", errors="replace")
        if path.suffix == ".patch":
            return {"text": History.redact(text), "truncated": len(data) > 2_000_000}
        events = []
        for line in text.splitlines():
            try:
                events.append(History.redact(json.loads(line)))
            except json.JSONDecodeError:
                # An event can still be in the middle of being appended.
                continue
        return events

    def optional(self, folder, name, default):
        try:
            return self.artifact(folder, name)
        except (KeyError, OSError, ValueError):
            return default

    def summary(self, folder):
        config = self.optional(folder, "config.json", {})
        result = self.optional(folder, "result.json", {})
        project = self.optional(folder, "project.json", {})
        assignment = self.optional(folder, "assignment.json", {})
        events = self.optional(folder, "events.jsonl", [])
        session = self.optional(folder, "session.json", None)
        latest = next((event for event in reversed(events) if event.get("event") == "review_validated"), {})
        if latest:
            result = result | {"latest_review": latest["verdict"]}
            if (result.get("outcome") == "invocation_limit" and session and "policy" in session and latest["verdict"] == "REVISION_REQUIRED"
                    and result.get("remaining_invocations", 0) > 0):
                reason = ("review_cycle_limit" if latest.get("cycle", 0) >= session["policy"]["max_cycles"]
                          else "insufficient_allowance")
                result = result | {"outcome": reason}
        return {
            "id": folder.name, "config": config, "result": result, "project": project.get("name") or config.get("studio_project"),
            "mode": config.get("mode", "discuss"), "assignment": assignment.get("assignment", ""),
            "started": next((event["time"] for event in events if event.get("event") == "run_started"), None),
            "ended": next((event["time"] for event in reversed(events) if event.get("event") == "run_finished"), None),
            "cycles": max((event.get("cycle", 0) for event in events), default=0),
            "models": sorted({call["model"] for call in session["calls"]}) if session else [],
        }

    def recent(self):
        return [self.summary(folder) for folder in sorted(self.directories(), key=lambda p: p.name, reverse=True)]

    def details(self, run_id):
        folder = self.locate(run_id)
        artifacts = sorted(path.name for path in folder.iterdir() if ARTIFACT.fullmatch(path.name))
        summary = self.summary(folder)
        events = self.optional(folder, "events.jsonl", [])
        team = self.optional(folder, "team.json", None)
        if team:
            team = {key: team[key] for key in ("goal", "invocation_ceiling", "revision", "next_speaker",
                    "proposal", "agreements", "open_questions", "differences", "needs_input", "in_flight",
                    "outcome", "reason", "conclusion")} | {"invocations": len(team["calls"])}
        return summary | {
            "artifacts": artifacts, "events": events, "conversation": self.conversation(folder, summary, events),
            "team": team,
            "session": self.optional(folder, "session.json", None),
            "project_details": self.optional(folder, "project.json", {}),
            "acceptance": self.optional(folder, "acceptance.json", {}),
        }

    def conversation(self, folder, summary, events):
        records = []
        if summary["assignment"]:
            records.append({"id": "owner", "participant": "owner", "text": summary["assignment"],
                            "time": summary["started"] or (events[0].get("time") if events else None)})
        pending = {}
        ordinal = 0
        for index, event in enumerate(events):
            kind, provider = event.get("event"), event.get("agent")
            if kind == "agent_started" and provider in AGENTS:
                ordinal += 1
                pending[provider] = (event.get("ordinal", ordinal), event)
            elif kind == "agent_finished" and provider in AGENTS:
                number, started = pending.pop(provider, (event.get("ordinal", ordinal), {}))
                artifact = self.optional(folder, f"{number:02d}-{provider}.json", {})
                error = artifact.get("error") or event.get("error")
                unvalidated = None
                if error and error.get("kind") == "invalid_team_message":
                    try:
                        rejected = json.loads(artifact.get("text"))
                        if isinstance(rejected, dict) and isinstance(rejected.get("summary"), str):
                            unvalidated = rejected["summary"][:3000]
                    except (TypeError, ValueError, RecursionError):
                        pass
                records.append({
                    "id": f"agent-{number}", "participant": "manager" if event.get("role") == "manager" else provider,
                    "time": event.get("time"), "role": event.get("role"), "task": event.get("task"),
                    "cycle": event.get("cycle"), "model": event.get("model") or summary["config"].get(f"{provider}_model"),
                    "text": None if error else event.get("summary", artifact.get("text")),
                    **({"unvalidated_text": unvalidated} if unvalidated else {}),
                    "error": error, "duration_seconds": event.get("duration_seconds"),
                    "exit_code": artifact.get("exit_code", event.get("exit_code")),
                    "usage": artifact.get("usage", event.get("usage")), "prompt_bytes": event.get("prompt_bytes"),
                    "reported_session_usage": artifact.get("reported_session_usage"),
                })
            elif kind in ("collaboration_turn_authorized", "team_owner_instruction") and event.get("instruction"):
                records.append({"id": f"event-{index}", "participant": "owner", "text": event["instruction"], **event})
            elif kind not in ("agent_started", "agent_finished"):
                records.append({"id": f"event-{index}", "participant": "controller", **event})
        return records

    def usage(self):
        grouping = {key: {} for key in ("provider", "role", "model", "project", "day")}
        for folder in self.directories():
            summary = self.summary(folder)
            events = self.optional(folder, "events.jsonl", [])
            session = self.optional(folder, "session.json", None)
            calls = [{**call, "agent": call["provider"]} for call in session["calls"]] if session else [
                event for event in events if event.get("event") == "agent_started" and event.get("agent") in AGENTS]
            for index, call in enumerate(calls, 1):
                provider = call["agent"]
                response = self.optional(folder, f"{call.get('ordinal', index):02d}-{provider}.json", {})
                counts = response.get("usage", call.get("usage", {}))
                labels = {
                    "provider": provider,
                    "role": call.get("role") or ("engineer" if provider == "antigravity" and summary["mode"] == "develop"
                                                  else "proposer" if provider == "antigravity" else "reviewer"),
                    "model": (call.get("model") or summary["config"].get(f"{provider}_model") or "Unknown model"),
                    "project": summary["project"] or "No project",
                    "day": (call.get("time") or summary["id"])[:10],
                }
                for group, label in labels.items():
                    # Provider remains a dimension so rows never silently mix counters.
                    totals = grouping[group].setdefault((label, provider), {
                        "label": label, "provider": provider, "invocations": 0,
                        "usage": dict.fromkeys(TOKEN_FIELDS, 0), "known": dict.fromkeys(TOKEN_FIELDS, 0),
                    })
                    totals["invocations"] += 1
                    for field in TOKEN_FIELDS:
                        count = counts.get(field)
                        if type(count) is int and count >= 0:
                            totals["usage"][field] += count
                            totals["known"][field] += 1
        for rows in grouping.values():
            for totals in rows.values():
                for field in TOKEN_FIELDS:
                    if totals["known"][field] != totals["invocations"]:
                        totals["usage"][field] = None
        return {group: sorted(rows.values(), key=lambda row: (row["label"], row["provider"]))
                for group, rows in grouping.items()}
