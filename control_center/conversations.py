"""Local Studio threads link to the engine's authoritative run artifacts."""

from hashlib import sha256
import json
import re
from threading import RLock
from uuid import uuid4

from agentbridge import History, utc_now
from bridge_projects import safe_path
from control_center.storage import read_json, write_json


IDENTIFIER = re.compile(r"[a-f0-9]{32}")
MENTION = re.compile(r"^@(\w+)\b\s*,?\s*", re.IGNORECASE)


def owner_text(value):
    value = value.strip()
    if not value or "\x00" in value or History.redact(value) != value:
        raise ValueError("Enter nonempty text without credentials or null characters.")
    return value


def route_message(text, recipient):
    text = owner_text(text)
    mention = MENTION.match(text)
    if mention:
        recipient = mention[1].lower()
        if recipient not in {"codex", "antigravity", "team"}:
            raise ValueError("Use @Codex, @Antigravity or @Team at the start of your message.")
        text = owner_text(text[mention.end():])
    return text, recipient


class Conversations:
    def __init__(self, root):
        self.directory = root / ".agentbridge-web" / "conversations"
        self.project_file = self.directory.parent / "archived-projects.json"
        self.lock = RLock()

    def path(self, identifier):
        if not IDENTIFIER.fullmatch(identifier):
            raise KeyError(identifier)
        return self.directory / (identifier + ".json")

    def get(self, identifier):
        record = read_json(self.path(identifier))
        if record is None:
            raise KeyError(identifier)
        return record

    def list(self):
        safe_path(self.directory)
        records = []
        for path in self.directory.glob("*.json"):
            if IDENTIFIER.fullmatch(path.stem):
                record = self.get(path.stem)
                records.append({key: value for key, value in record.items() if key != "entries"})
        return sorted(records, key=lambda record: record["updated_at"], reverse=True)

    def create(self, project, title):
        now = utc_now()
        record = {"id": uuid4().hex, "project": project, "title": owner_text(title), "archived": False,
                  "created_at": now, "updated_at": now, "entries": []}
        write_json(self.path(record["id"]), record)
        return record

    def update(self, identifier, title, archived):
        with self.lock:
            record = self.get(identifier)
            if title is not None:
                record["title"] = owner_text(title)
            if archived is not None:
                record["archived"] = archived
            record["updated_at"] = utc_now()
            write_json(self.path(identifier), record)
            return record

    def archived_projects(self):
        return read_json(self.project_file, [])

    def archive_project(self, project, archived):
        with self.lock:
            names = set(self.archived_projects())
            if archived:
                names.add(project)
            else:
                names.discard(project)
            write_json(self.project_file, sorted(names))
            return sorted(names)

    def start(self, identifier, request_id, request, entry, launch):
        fingerprint = sha256(json.dumps(request, sort_keys=True).encode("utf-8")).hexdigest()
        with self.lock:
            record = self.get(identifier)
            existing = next((item for item in record["entries"] if item["request_id"] == request_id), None)
            if existing:
                if existing["fingerprint"] != fingerprint:
                    raise ValueError("That message ID is already associated with a different request.")
                return existing
            if record["archived"] or record["project"] in self.archived_projects():
                raise ValueError("Restore the conversation and project before starting another turn.")

            def link(state):
                # Persist before dispatch so a lost response or restart cannot launch this request twice.
                result = entry | {"request_id": request_id, "fingerprint": fingerprint,
                                  "run_id": state["id"], "time": state["submitted"]}
                record["entries"].append(result)
                record["updated_at"] = result["time"]
                write_json(self.path(identifier), record)

            launch(record, link)
            return record["entries"][-1]


def discussion_context(thread, history):
    messages = []
    for entry in [item for item in thread["entries"] if item["kind"] == "discussion"][-3:]:
        try:
            result = history.details(entry["run_id"])["conversation"]
        except KeyError:
            continue
        messages.extend({"participant": row["participant"], "text": row["text"][:650]}
                        for row in result if row.get("text") and row["participant"] != "controller")
    return messages[-6:]
