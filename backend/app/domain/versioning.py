"""Pure workflow snapshot construction and value-free comparisons for published runs."""
from __future__ import annotations

import ast
from collections import defaultdict
from difflib import SequenceMatcher
from hashlib import sha256
import json
from typing import Callable, Iterator

from app.models import Workflow, WorkflowCreate, WorkflowStep

MAX_WORKFLOW_DEPTH = 12
_ROOT_FIELDS = set(WorkflowCreate.model_fields) - {"hotkey"}
_STEP_FIELDS = set(WorkflowStep.model_fields) - {"id", "children", "else_children"}


def definition(workflow: Workflow) -> dict:
    # A binding, its credentials and run history belong to the live installation.
    return workflow.model_dump(mode="json", include=_ROOT_FIELDS)


def canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def revision(definitions: dict[str, dict]) -> str:
    return sha256(canonical(definitions).encode("utf-8")).hexdigest()


def _python_calls(code: str) -> Iterator[str]:
    try:
        tree = ast.parse(code)
        compile(tree, "<workflow>", "exec")
    except (SyntaxError, ValueError, RecursionError) as exc:
        raise ValueError("Python 代码有语法错误，请先修复再发布") from exc
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "call_workflow" and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "ctx"):
            continue
        arg = node.args[0] if node.args else next(
            (kw.value for kw in node.keywords if kw.arg == "workflow_id"), None)
        if not isinstance(arg, ast.Constant) or not isinstance(arg.value, str):
            raise ValueError("无法冻结动态子流程，请把 ctx.call_workflow 的流程 ID 改为固定字符串")
        yield arg.value


def _dependencies(workflow: Workflow) -> Iterator[str]:
    if not workflow.steps:
        if not workflow.script_code.strip():
            raise ValueError("流程没有可执行内容，请先添加步骤或脚本")
        yield from _python_calls(workflow.script_code)
        return
    if not any(s.enabled for s in workflow.steps):
        raise ValueError("流程没有启用的步骤")
    seen = set()
    pending = [(s, True) for s in workflow.steps]
    while pending:
        step, active = pending.pop()
        if not step.id.strip() or step.id in seen:
            raise ValueError("步骤 ID 为空或重复，请修复后再发布")
        seen.add(step.id)
        active = active and step.enabled
        pending.extend((child, active) for child in (*step.children, *step.else_children))
        if not active:
            continue
        if step.type == "call_workflow":
            yield str(step.params.get("workflow_id") or "").strip()
        elif step.type == "python_script":
            yield from _python_calls(str(step.params.get("code") or ""))


def capture(root: Workflow, get_workflow: Callable[[str], Workflow | None]) -> tuple[dict[str, dict], str]:
    """Visit each reachable draft once inside the caller's SQLite snapshot."""
    definitions = {}
    visiting: set[str] = set()
    depths: dict[str, int] = {}

    def visit(wid: str) -> int:
        if not wid or "{{" in wid or "}}" in wid:
            raise ValueError("发布时需要固定的子流程 ID，请检查子流程调用")
        if wid in visiting:
            raise ValueError("子流程之间存在循环调用，无法发布")
        if wid in depths:
            return depths[wid]
        if len(visiting) >= MAX_WORKFLOW_DEPTH:
            raise ValueError("子流程嵌套深度超过 12 层")
        workflow = root if wid == root.id else get_workflow(wid)
        if not workflow:
            raise ValueError("引用的子流程已不存在，请检查子流程调用")
        definitions[wid] = definition(workflow)
        visiting.add(wid)
        depth = 1 + max((visit(child) for child in _dependencies(workflow)), default=0)
        visiting.remove(wid)
        if depth > MAX_WORKFLOW_DEPTH:
            raise ValueError("子流程嵌套深度超过 12 层")
        depths[wid] = depth
        return depth

    try:
        visit(root.id)
    except ValueError as exc:
        # An invalid draft can still be compared with, or replaced by, a known version.
        return definitions, str(exc)
    return definitions, ""


def _index(steps: list[dict]):
    by_id, groups = {}, defaultdict(list)
    pending = [(steps, ("", "root"))]
    while pending:
        siblings, group = pending.pop()
        for step in siblings:
            sid = step["id"]
            by_id[sid] = (step, group)
            groups[group].append(sid)
            for branch in ("children", "else_children"):
                if step[branch]:
                    pending.append((step[branch], (sid, branch)))
    return by_id, groups


def compare(workflow_id: str, before: dict[str, dict], after: dict[str, dict]) -> dict:
    """Summarize structural changes without returning script source, values or credentials."""
    old, new = before[workflow_id], after[workflow_id]
    left, old_groups = _index(old["steps"])
    right, new_groups = _index(new["steps"])
    common = left.keys() & right.keys()
    moved = {sid for sid in common if left[sid][1] != right[sid][1]}
    for group in old_groups.keys() & new_groups.keys():
        a = [sid for sid in old_groups[group] if sid in common and sid not in moved]
        b = [sid for sid in new_groups[group] if sid in common and sid not in moved]
        if a != b:
            stable = set()
            for i, _, size in SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks():
                stable.update(a[i:i + size])
            moved.update(set(a) - stable)
    changes = []
    for sid in (*right, *(sid for sid in left if sid not in right)):
        step = (right.get(sid) or left[sid])[0]
        fields = []
        if sid not in common:
            kind = "added" if sid in right else "removed"
        else:
            fields = sorted(key for key in _STEP_FIELDS if canonical(left[sid][0][key]) != canonical(step[key]))
            if not fields and sid not in moved:
                continue
            kind = "moved" if sid in moved else "changed"
        changes.append({"kind": kind, "step_id": sid, "step_name": step["name"][:120], "fields": fields})
    changed_fields = sorted(k for k in _ROOT_FIELDS - {"steps"} if canonical(old[k]) != canonical(new[k]))
    deps = {
        "added": len(after.keys() - before.keys()),
        "removed": len(before.keys() - after.keys()),
        "changed": sum(canonical(before[k]) != canonical(after[k])
                       for k in (before.keys() & after.keys()) - {workflow_id}),
    }
    return {"draft_revision": revision(after), "changes": changes[:200], "changed_fields": changed_fields,
            "dependencies": deps, "total_changes": len(changes) + len(changed_fields) + sum(deps.values()),
            "truncated": len(changes) > 200}
