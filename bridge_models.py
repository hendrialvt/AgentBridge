"""Installed CLI model discovery. These commands request catalogs, never inference."""

import json
import re

from bridge_adapters import run_process
from bridge_projects import ProjectError, require


MODEL_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_./:-]{0,119}")
EFFORTS = ("minimal", "low", "medium", "high", "xhigh")


def discover_models(config, root, *, output_limit=None):
    def query(executable, *args):
        result, stdout, _ = run_process([executable, *args], root, min(30, config.timeout_seconds),
                                        output_limit=output_limit)
        require(not result.error and result.exit_code == 0, "model_catalog_failed",
                "The installed CLI did not return its model catalog.")
        try:
            return stdout.decode("utf-8-sig")
        except UnicodeError:
            raise ProjectError("model_catalog_failed", "The model catalog was not valid UTF-8.") from None

    antigravity = []
    for line in query(config.antigravity_executable, "models").splitlines():
        model, separator, label = line.partition("\t")
        if separator and MODEL_ID.fullmatch(model) and label.strip():
            antigravity.append({"id": model, "name": label.strip()[:120]})
    try:
        rows = json.loads(query(config.codex_executable, "debug", "models", "--bundled"))["models"]
        codex = [
            {"id": row["slug"], "name": row.get("display_name", row["slug"]),
             "efforts": [entry["effort"] for entry in row["supported_reasoning_levels"]
                         if entry["effort"] in EFFORTS]}
            for row in rows if row.get("visibility") == "list" and MODEL_ID.fullmatch(row["slug"])
        ]
    except (KeyError, ValueError, TypeError, AttributeError):
        raise ProjectError("model_catalog_failed", "The bundled Codex model catalog was malformed.") from None
    require(antigravity and codex, "model_catalog_failed", "An installed CLI returned an empty model catalog.")
    return {"antigravity": antigravity, "codex": codex}
