"""Manager plan wire format, session schema and authoritative validation."""

import json
import re

from bridge_projects import ProjectError, relative_path


TASK_ID_PATTERN = r"[a-z][a-z0-9-]{0,23}"
TASK_ID = re.compile(TASK_ID_PATTERN)
TASK_ID_RULE = ("Use unique task IDs of 1–24 ASCII characters starting with a lowercase letter, then lowercase "
                "letters, digits or hyphens. Valid examples: t1, normalize-queue, add-tests.")
SECURITY = re.compile(r"\b(?:security|auth(?:entication|orization)?|credential|permission enforcement|permission escalation|"
                      r"permission checks?|cryptograph\w*|"
                      r"sandbox|privilege|csrf|xss|injection|access control)\b", re.I)
NO_ESCALATION = re.compile(r"\b(?:do not|never)\b[^.!?\n]{0,160}?\b(request permission escalation)\b", re.I)
DISPOSITIONS = ("READY", "BLOCKED")
PLAN_FIELDS = {"disposition", "summary", "tasks"}
TASK_FIELDS = {"id", "title", "description", "dependencies", "criteria", "paths", "verification", "model",
               "effort", "profile", "security_critical"}
TEXT_LIMITS = {"title": 140, "description": 3000, "summary": 3000}


class PlanValidationError(ProjectError):
    def __init__(self, errors):
        kinds = {kind for kind, _ in errors}
        self.findings = [message for _, message in errors]
        super().__init__(kinds.pop() if len(kinds) == 1 else "invalid_plan", "\n".join(self.findings))

    @property
    def details(self):
        return super().details | {"findings": self.findings}


def valid_text(value, maximum=3000):
    return isinstance(value, str) and bool(value.strip()) and len(value) <= maximum and "\0" not in value


def next_task(tasks, status):
    return next((task for task in tasks if status[task["id"]] == "pending"
                 and all(status[dependency] == "completed" for dependency in task["dependencies"])), None)


def max_ready_tasks(policy, remaining):
    return max(0, min(policy.max_tasks, (remaining - required_calls(0)) // 2))


def required_calls(tasks):
    return 2 * tasks + 1


def verification_ids(project):
    return list(range(1, len(project.verification) + 1))


def session_schema(template, policy, project, criteria, profiles, remaining):
    """Bind provider-supported schema constraints to the same values checked on the host."""
    tasks = template["properties"]["tasks"]
    tasks["maxItems"] = max_ready_tasks(policy, remaining)
    fields = tasks["items"]["properties"]
    fields["criteria"].update(minItems=1, maxItems=len(criteria), items={"type": "string", "enum": list(criteria)})
    checks = verification_ids(project)
    fields["verification"].update(minItems=len(checks), maxItems=len(checks),
                                  items={"type": "integer", "enum": checks})
    for key, choices in (("model", policy.implementation_models), ("effort", policy.reviewer_efforts), ("profile", profiles)):
        fields[key]["enum"] = list(choices)
    exact = [path for path in project.allowed_paths if not path.endswith("/")]
    prefixes = [path for path in project.allowed_paths if path.endswith("/")]
    path_options = [{"type": "string", "enum": exact}] if exact else []
    for prefix in prefixes:
        escaped = re.sub(r"([.^$*+?{}\[\]\\|()])", r"\\\1", prefix)
        path_options.append({"type": "string", "pattern": f"^{escaped}.+$"})
    fields["paths"].update(minItems=1, items=path_options[0] if len(path_options) == 1 else {"anyOf": path_options})
    return template


def example_plan(policy, project, criteria, tracked, remaining):
    if not max_ready_tasks(policy, remaining):
        return {"disposition": "BLOCKED", "summary": "The remaining allowance cannot cover a task and assessment.",
                "tasks": []}
    paths = list(dict.fromkeys(path for path in (*project.allowed_paths, *tracked)
                              if not path.endswith("/") and project.allows(path)))
    if not paths:
        paths = [project.allowed_paths[0] + "example.py"]
    return {"disposition": "READY", "summary": "One task covers the authorized objective.", "tasks": [{
        "id": "t1", "title": "Implement the requested change", "description": "Implement the objective and cover its criteria.",
        "dependencies": [], "criteria": list(criteria), "paths": paths[:4], "verification": verification_ids(project),
        "model": policy.implementation_models[0], "effort": policy.reviewer_efforts[0],
        "profile": policy.minimum_profile, "security_critical": False,
    }]}


def validate_plan(plan, policy, project, criteria, objective, profiles, *, remaining=None):
    """Collect independent contract violations before any tasks reach the scheduler."""
    errors = []

    def reject(field, value, expected, kind="invalid_plan"):
        shown = ascii(value)
        if len(shown) > 240:
            shown = shown[:237] + "..."
        errors.append((kind, f"{field}: {shown}. {expected}"))

    def fields(location, value, expected):
        if not isinstance(value, dict):
            reject(location, value, "Expected an object.")
            return False
        for key in sorted(expected - value.keys()):
            errors.append(("invalid_plan", f"{location}.{key}: missing required field."))
        for key in sorted(value.keys() - expected):
            reject(location + "." + ascii(key), value[key], "Unexpected field. Return only fields in the schema.")
        return True

    def references(location, values, expected, check, *, nonempty=False):
        if not isinstance(values, list) or (nonempty and not values):
            reject(location, values, expected)
            return None
        accepted = set()
        for i, value in enumerate(values):
            error = check(value)
            if error:
                kind, message = error
                reject(f"{location}[{i}]", value, message, kind)
            elif value in accepted:
                reject(f"{location}[{i}]", value, "Duplicate reference. Each reference must appear once.")
            else:
                accepted.add(value)
        return accepted

    if fields("plan", plan, PLAN_FIELDS):
        disposition, summary, tasks = plan.get("disposition"), plan.get("summary"), plan.get("tasks")
        if "disposition" in plan and disposition not in DISPOSITIONS:
            reject("disposition", disposition, "Expected READY or BLOCKED.")
        if "summary" in plan and not valid_text(summary, TEXT_LIMITS["summary"]):
            reject("summary", summary, "Expected nonempty prose of at most 3000 characters without NUL.")
        if isinstance(tasks, list):
            if disposition == "BLOCKED" and tasks:
                reject("tasks", len(tasks), "BLOCKED requires an empty task list.")
            if disposition == "READY":
                calls = policy.max_invocations - 1 if remaining is None else remaining
                limit = max_ready_tasks(policy, calls)
                if not 1 <= len(tasks) <= limit:
                    reject("tasks", len(tasks), f"READY needs at least one task and allows at most {limit}. "
                           f"{calls} calls remain, with two per task and one for final assessment.")
            validate_tasks(tasks, disposition, policy, project, criteria, profiles, fields, references, reject, errors)
        elif "tasks" in plan:
            reject("tasks", tasks, "Expected an array of task objects.")
    if errors:
        raise PlanValidationError(errors)
    return plan | {"tasks": [task | review_selection(task, policy, profiles, criteria, objective)
                            for task in plan["tasks"]]}


def review_selection(task, policy, profiles, criteria, objective):
    context = " ".join([objective, task["title"], task["description"], *(criteria[key] for key in task["criteria"])])
    guardrails = [match.span(1) for match in NO_ESCALATION.finditer(context)]
    signal = next((match for match in SECURITY.finditer(context)
                   if not any(start <= match.start() < end for start, end in guardrails)), None)
    floor = "STRICT" if task["security_critical"] or signal else policy.minimum_profile
    effective = profiles[max(profiles.index(task["profile"]), profiles.index(floor))]
    reasons = [f"Owner minimum {policy.minimum_profile}; Manager recommendation {task['profile']}."]
    if task["security_critical"]:
        reasons.append("Manager marked the task security-critical.")
    if signal:
        reasons.append(f"Security-related scope matched {signal.group()!r}.")
    return {"effective_profile": effective, "review_profile_reason": " ".join(reasons)}


def validate_tasks(tasks, disposition, policy, project, criteria, profiles, fields, references, reject, errors):
    ids, covered, graph = set(), set(), []
    checks = verification_ids(project)
    for index, task in enumerate(tasks):
        location = f"tasks[{index}]"
        if not fields(location, task, TASK_FIELDS):
            continue
        identifier = task.get("id")
        valid_id = isinstance(identifier, str) and TASK_ID.fullmatch(identifier)
        if "id" in task and not valid_id:
            reject(location + ".id", identifier, f"Invalid task ID {ascii(identifier)[:82]}. {TASK_ID_RULE}")
        elif valid_id and identifier in ids:
            errors.append(("invalid_plan", f"{location}.id: Duplicate task ID {identifier!r}."))
        elif valid_id:
            ids.add(identifier)
        for key in ("title", "description"):
            maximum = TEXT_LIMITS[key]
            if key in task and not valid_text(task[key], maximum):
                reject(f"{location}.{key}", task[key], f"Expected nonempty prose of at most {maximum} characters without NUL.")
        if "security_critical" in task and type(task["security_critical"]) is not bool:
            reject(location + ".security_critical", task["security_critical"], "Expected a JSON boolean.")
        if "criteria" in task:
            expected = "Expected exact owner criterion IDs: " + ", ".join(criteria) + "."
            covered.update(references(location + ".criteria", task["criteria"], expected,
                                      lambda value: None if isinstance(value, str) and value in criteria
                                      else ("invalid_plan", expected), nonempty=True) or ())
        if "paths" in task:
            expected = f"Expected a literal repository-relative file in {list(project.allowed_paths)!r}."
            references(location + ".paths", task["paths"], expected, lambda value: path_error(project, value, expected),
                       nonempty=True)
        if "verification" in task:
            value = task["verification"]
            if not isinstance(value, list) or any(type(item) is not int for item in value) or value != checks:
                reject(location + ".verification", value, f"Expected all verification IDs in owner order: {checks}.")
        for key, choices, kind in (("model", policy.implementation_models, "unauthorized_model"),
                                   ("effort", policy.reviewer_efforts, "unauthorized_model"),
                                   ("profile", profiles, "invalid_plan")):
            if key in task and task[key] not in choices:
                reject(f"{location}.{key}", task[key], f"Expected one of {list(choices)!r}.", kind)
        graph.append((location, identifier if valid_id else None, task.get("dependencies", [])))

    if disposition == "READY" and covered != criteria.keys():
        errors.append(("invalid_plan", f"criteria: Missing owner criterion coverage: {', '.join(sorted(criteria.keys() - covered))}."))
    scheduled = {}
    for location, identifier, dependencies in graph:
        def dependency_error(value):
            if not isinstance(value, str) or not TASK_ID.fullmatch(value):
                return "invalid_plan", f"Invalid dependency {ascii(value)[:82]} for task {identifier!r}. {TASK_ID_RULE}"
            if value == identifier:
                return "invalid_plan", f"Task {identifier!r} cannot depend on itself. Expected another task ID."
            if value not in ids:
                return "invalid_plan", f"Unknown dependency {value!r} for task {identifier!r}. Expected one of {sorted(ids)!r}."
            return None

        accepted = references(location + ".dependencies", dependencies, "Expected a list of exact task IDs.", dependency_error)
        if identifier is not None:
            scheduled.setdefault(identifier, {"id": identifier, "dependencies": set()})["dependencies"].update(accepted or ())
    if scheduled:
        status = dict.fromkeys(scheduled, "pending")
        for _ in scheduled:
            task = next_task(scheduled.values(), status)
            if task is None:
                stuck = ", ".join(sorted(key for key, value in status.items() if value == "pending"))
                errors.append(("invalid_plan", f"dependencies: A dependency cycle leaves {stuck} unschedulable. "
                               "Expected an acyclic graph."))
                break
            status[task["id"]] = "completed"


def path_error(project, value, expected):
    try:
        if relative_path(value) == value and project.allows(value):
            return None
    except ProjectError:
        pass
    return "unauthorized_scope", expected
