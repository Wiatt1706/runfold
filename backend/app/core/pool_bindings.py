"""Read direct pool references from saved workflow steps and literal SDK calls."""
from __future__ import annotations

import ast
from collections.abc import Iterable, Iterator

from app.models import Workflow, WorkflowStep


def _script_refs(code: str) -> Iterator[str]:
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError):
        return
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        method = node.func.attr
        owner = node.func.value
        if method == "iter_pool":
            context = owner
        elif (isinstance(owner, ast.Attribute) and owner.attr == "pool"
              and method in {"pop", "push", "update", "find", "remaining", "read_item", "current_row_id", "acquire"}):
            context = owner.value
        else:
            continue
        if not isinstance(context, ast.Name) or context.id != "ctx":
            continue
        key = "name" if method == "acquire" else "pool_name"
        arg = node.args[0] if node.args else next((kw.value for kw in node.keywords if kw.arg == key), None)
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            yield arg.value.strip()


def _step_refs_split(steps: Iterable[WorkflowStep]) -> tuple[list[str], list[str]]:
    structured: list[str] = []
    script: list[str] = []
    for step in steps:
        if step.type in {"pool_pop", "pool_push", "pool_update", "pool_find"} or (
            step.type == "loop" and step.params.get("loop_mode") == "data_pool"
        ):
            pid = str(step.params.get("pool_id") or "").strip()
            pname = str(step.params.get("pool_name") or "").strip()
            if pid:
                structured.append(pid)
            if pname:
                structured.append(pname)
        elif step.type == "python_script":
            script.extend(_script_refs(str(step.params.get("code") or "")))
        c_st, c_sc = _step_refs_split(step.children)
        structured.extend(c_st)
        script.extend(c_sc)
        e_st, e_sc = _step_refs_split(step.else_children)
        structured.extend(e_st)
        script.extend(e_sc)
    return structured, script


def pool_bindings(workflows: Iterable[Workflow]) -> list[dict]:
    result = []
    for workflow in workflows:
        if workflow.steps:
            st_refs, sc_refs = _step_refs_split(workflow.steps)
        else:
            st_refs, sc_refs = [], list(_script_refs(workflow.script_code or ""))
        structured = sorted(set(st_refs) - {""})
        script = sorted(set(sc_refs) - {""})
        names = sorted((set(structured) | set(script)) - {""})
        if names:
            result.append({
                "id": workflow.id,
                "name": workflow.name,
                "refs": names,
                "structured_refs": structured,
                "script_refs": script,
            })
    return result
