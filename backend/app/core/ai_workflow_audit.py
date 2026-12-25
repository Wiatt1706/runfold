"""Static workflow architectural self-audit and surgical step tree patcher for AI compilation."""
from __future__ import annotations

import re
from typing import Any, Callable

from app.core.code_sync import python_to_steps
from app.core.diagnostics import diagnose_workflow as static_diagnose_workflow
from app.database import db as _default_db
from app.models import (
    WorkflowCreate,
    WorkflowInput,
    WorkflowOutput,
    WorkflowSettings,
    WorkflowStep,
)

_get_db: Callable[[], Any] = lambda: _default_db


def set_audit_db_getter(getter: Callable[[], Any]) -> None:
    """Allow `patch('app.core.ai_tools.db', ...)` in unit tests to remain effective."""
    global _get_db
    _get_db = getter


_NO_AI_RE = re.compile(
    r"(?:不使用|不用|不要用|禁止使用|零|无|去掉|不依赖)\s*(?:ai|大模型|llm|智能体)(?:\s*步骤|\s*节点)?|纯确定性",
    re.IGNORECASE,
)
_BRITTLE_CLASS_RE = re.compile(
    r"\.(?:css-[a-z0-9]{4,}|sc-[a-z0-9]{4,}|jss\d+|_[a-z0-9]{6,}|[a-z]+_[a-z0-9]{6,})",
    re.IGNORECASE,
)
_TPL_FIELD_RE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\.([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")


def _flatten_step_index(steps: list[WorkflowStep], *, max_items: int = 80) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []

    def _walk(items: list[WorkflowStep], depth: int, parent_id: str) -> None:
        for st in items:
            if len(out) >= max_items:
                return
            out.append({
                "index": len(out) + 1,
                "id": st.id,
                "type": st.type,
                "name": st.name,
                "enabled": st.enabled,
                "depth": depth,
                **({"parent_id": parent_id} if parent_id else {}),
                **({"children_count": len(st.children)} if st.children else {}),
            })
            if st.children:
                _walk(st.children, depth + 1, st.id)
            if st.else_children:
                _walk(st.else_children, depth + 1, st.id)

    _walk(steps, 0, "")
    return out


def _parse_workflow_io_and_settings(
    args: dict[str, Any],
    *,
    base_variables: dict[str, Any] | None = None,
    base_settings: WorkflowSettings | None = None,
) -> tuple[dict[str, Any] | None, list[WorkflowInput] | None, list[WorkflowOutput] | None, dict[str, Any] | None]:
    variables: dict[str, Any] | None = None
    if isinstance(args.get("variables"), dict):
        merged_vars = dict(base_variables or {})
        merged_vars.update(args["variables"])
        variables = merged_vars

    inputs: list[WorkflowInput] | None = None
    if isinstance(args.get("inputs"), list):
        inputs = [
            WorkflowInput(
                key=str(item.get("key") or "").strip(),
                type=item.get("type") if item.get("type") in ("string", "number", "boolean", "json", "any") else "string",
                required=bool(item.get("required", False)),
                default=item.get("default"),
                desc=str(item.get("desc") or ""),
            )
            for item in args["inputs"]
            if isinstance(item, dict) and str(item.get("key") or "").strip()
        ]

    outputs: list[WorkflowOutput] | None = None
    if isinstance(args.get("outputs"), list):
        outputs = [
            WorkflowOutput(
                key=str(item.get("key") or "").strip(),
                desc=str(item.get("desc") or ""),
            )
            for item in args["outputs"]
            if isinstance(item, dict) and str(item.get("key") or "").strip()
        ]

    settings_dict: dict[str, Any] | None = None
    if isinstance(args.get("settings"), dict) and args["settings"]:
        base_dump = (base_settings or WorkflowSettings()).model_dump()
        valid_fields = set(WorkflowSettings.model_fields.keys())
        for k, v in args["settings"].items():
            if k in valid_fields:
                base_dump[k] = v
        try:
            settings_dict = WorkflowSettings(**base_dump).model_dump()
        except Exception:
            settings_dict = None

    return variables, inputs, outputs, settings_dict


def _extract_tpl_field_refs(obj: Any) -> list[tuple[str, str]]:
    refs: list[tuple[str, str]] = []
    if isinstance(obj, str):
        refs.extend(_TPL_FIELD_RE.findall(obj))
    elif isinstance(obj, dict):
        for v in obj.values():
            refs.extend(_extract_tpl_field_refs(v))
    elif isinstance(obj, list):
        for v in obj:
            refs.extend(_extract_tpl_field_refs(v))
    return refs


def audit_compiled_workflow_steps(
    steps: list[WorkflowStep],
    user_prompt: str = "",
    *,
    variables: dict[str, Any] | None = None,
    inputs: list[WorkflowInput] | None = None,
    workflow_id: str = "",
    is_append: bool = False,
    db_override: Any = None,
    skip_db_scan: bool = False,
) -> tuple[list[str], list[str]]:
    """General-purpose architectural self-audit for AI-compiled workflows."""
    errors: list[str] = []
    warnings: list[str] = []
    forbid_ai = bool(user_prompt and _NO_AI_RE.search(user_prompt))

    def _uses_pool(items: list[WorkflowStep]) -> bool:
        for st in items:
            if st.type in ("pool_pop", "pool_push", "pool_update", "pool_find") or (
                st.type == "loop" and (st.params or {}).get("loop_mode") == "data_pool"
            ):
                return True
            if (st.children and _uses_pool(st.children)) or (st.else_children and _uses_pool(st.else_children)):
                return True
        return False

    store = db_override or _get_db()
    pool_fields_map: dict[str, set[str]] = {}
    if not skip_db_scan and _uses_pool(steps):
        try:
            for pool_meta in store.list_pools():
                fkeys = {
                    str(f.get("field_key") or "").strip()
                    for f in (pool_meta.get("fields") or [])
                    if str(f.get("field_key") or "").strip()
                }
                for ident in (pool_meta.get("name"), pool_meta.get("id")):
                    if ident:
                        pool_fields_map[str(ident)] = fkeys
        except Exception:
            pool_fields_map = {}

    stats = {
        "total": 0,
        "has_web_action": False,
        "has_web_entry": False,
        "has_pool_usage": False,
        "has_group_or_loop": False,
    }

    def _walk(step_list: list[WorkflowStep], in_loop: bool = False, pool_vars: dict[str, str] | None = None) -> None:
        active_pool_vars = dict(pool_vars or {})
        for st in step_list:
            stats["total"] += 1
            p = st.params or {}
            if forbid_ai and st.type in ("ai_agent", "ai_ask"):
                errors.append(
                    f"用户明确要求不使用 AI 步骤，但流程包含 [{st.type}]「{st.name}」。"
                    f"请改用确定性 ctx.web.*（配合 until_selector / precondition / selector_candidates）与 ctx.approval.request 实现。"
                )

            if st.type in ("web_connect", "web_goto"):
                stats["has_web_entry"] = True
            if st.type in ("web_click", "web_input", "web_extract", "web_select", "web_wait", "web_scroll"):
                stats["has_web_action"] = True
            if st.type in ("pool_pop", "pool_push", "pool_update", "pool_find") or (
                st.type == "loop" and p.get("loop_mode") == "data_pool"
            ):
                stats["has_pool_usage"] = True
            if st.type in ("step_group", "loop", "loop_list"):
                stats["has_group_or_loop"] = True

            if st.type == "python_script":
                raw_py = str(p.get("code") or "")
                if "ctx." in raw_py:
                    warnings.append(
                        f"步骤「{st.name}」退化为不可视化编辑的 python_script 代码块（包含 ctx.* 动态表达式或 f-string）；"
                        f"请改用纯字面量参数与 '{{{{var}}}}' / '{{{{row.field}}}}' 模板语法，使其编译为标准可视化步骤，方便用户直观查看与复用。"
                    )

            if st.type == "loop_list" and str(p.get("source_mode") or "web_cards") == "web_cards":
                stats["has_web_action"] = True
                has_child_web = any(
                    c.type.startswith("web_") or c.type == "human_approval" for c in (st.children or [])
                )
                if p.get("click_before_children", True) is not False and has_child_web:
                    if str(p.get("return_mode") or "none") == "none":
                        warnings.append(
                            f"列表循环「{st.name}」点击卡片后执行子步骤但未配置 return_mode='auto'，"
                            f"子步骤打开的新标签页或页内弹窗不会自动清理，建议加上 return_mode='auto'。"
                        )

            if st.type == "condition_if" and str(p.get("cond_type") or "") == "web_element":
                sel = str(p.get("selector") or "")
                if str(p.get("match_mode") or "exists") == "exists" and any(
                    k in sel.lower() for k in ("login", "登录", "modal", "dialog", "popup")
                ):
                    warnings.append(
                        f"条件分支「{st.name}」检测登录/弹窗元素时使用了默认的 match_mode='exists'，"
                        f"可能误命中隐藏 DOM 模板，建议改为 match_mode='visible', wait_ms=2500。"
                    )

            if st.type in ("web_click", "web_input", "web_extract", "web_select", "web_wait"):
                sel = str(p.get("selector") or "").strip()
                cands = p.get("selector_candidates") or []
                if st.type in ("web_click", "web_input") and not sel.startswith(("//", "(//")) and sel.count(",") >= 2 and not cands:
                    warnings.append(
                        f"步骤「{st.name}」把多个候选选择器用逗号拼在主 selector 里，浏览器会按 DOM 顺序而非优先级命中（易误点顶部/背景链接）；"
                        f"建议拆分为主 selector + selector_candidates=[...]。"
                    )
                if sel and not cands and (_BRITTLE_CLASS_RE.search(sel) or sel.count(":nth-child(") >= 3 or sel.count(":nth-of-type(") >= 3):
                    warnings.append(
                        f"步骤「{st.name}」使用了脆弱的哈希类名或深层 nth-child 选择器 ({sel[:60]}) 且未配置 selector_candidates；"
                        f"请先用 inspect_live_page / verify_web_selector 获取稳定属性选择器并补充 selector_candidates。"
                    )

            if pool_fields_map:
                if st.type in ("pool_push", "pool_update"):
                    pname = str(p.get("pool_name") or "").strip()
                    cells = p.get("cells")
                    defined = pool_fields_map.get(pname)
                    if defined and isinstance(cells, dict):
                        bad_keys = [k for k in cells.keys() if str(k) not in defined]
                        if bad_keys:
                            warnings.append(
                                f"步骤「{st.name}」写入数据池「{pname}」时使用了未定义字段 {bad_keys}；"
                                f"该表已定义 field_key 为 {sorted(defined)}。"
                            )
                elif st.type == "pool_find":
                    pname = str(p.get("pool_name") or "").strip()
                    fkey = str(p.get("field_key") or "").strip()
                    defined = pool_fields_map.get(pname)
                    if defined and fkey and fkey not in defined:
                        warnings.append(
                            f"步骤「{st.name}」检索数据池「{pname}」使用了未定义字段 '{fkey}'；"
                            f"该表已定义 field_key 为 {sorted(defined)}。"
                        )
                if active_pool_vars:
                    for root_var, fkey in _extract_tpl_field_refs(p):
                        if root_var in active_pool_vars and fkey not in ("_id", "_pool_id"):
                            pname = active_pool_vars[root_var]
                            defined = pool_fields_map.get(pname)
                            if defined and fkey not in defined:
                                warnings.append(
                                    f"步骤「{st.name}」引用了 {{{{{root_var}.{fkey}}}}}，但数据池「{pname}」中无此字段；"
                                    f"可用 field_key：{sorted(defined)}。"
                                )

            if st.type == "human_approval" and in_loop:
                on_rej = str(p.get("on_reject") or "fail")
                if on_rej not in ("skip_item", "continue"):
                    warnings.append(
                        f"循环内审批步骤「{st.name}」未设置 on_reject='skip_item'，"
                        f"用户拒绝单条时会中断整轮循环；建议添加 on_reject='skip_item'。"
                    )

            child_pool_vars = dict(active_pool_vars)
            if st.type == "loop" and p.get("loop_mode") == "data_pool":
                iv = str(p.get("item_var") or "row").strip()
                pn = str(p.get("pool_name") or "").strip()
                if iv and pn:
                    child_pool_vars[iv] = pn
            elif st.type == "loop" and p.get("loop_mode") != "data_pool":
                iv = str(p.get("item_var") or "").strip()
                child_pool_vars.pop(iv, None)

            child_in_loop = in_loop or st.type in ("loop", "loop_list")
            if st.children:
                _walk(st.children, in_loop=child_in_loop, pool_vars=child_pool_vars)
            if st.else_children:
                _walk(st.else_children, in_loop=in_loop, pool_vars=active_pool_vars)

    _walk(steps, in_loop=False)

    if not is_append and stats["has_web_action"] and not stats["has_web_entry"]:
        warnings.append(
            "流程包含网页操作步骤，但开头缺少 ctx.web.connect(...) 或 ctx.web.goto(...)，"
            "独立运行时将无法自动连接浏览器页面。"
        )
    if not is_append and stats["total"] >= 7 and not (variables or inputs or stats["has_pool_usage"]):
        warnings.append(
            "当前流程较复杂但未声明 variables / inputs 或关联数据池，关键网址、关键词或阈值若硬编码在步骤中将不利于人工复用；"
            "建议通过 variables/inputs 参数化或抽离至数据池。"
        )
    if not is_append and stats["total"] >= 9 and not stats["has_group_or_loop"]:
        warnings.append(
            "步骤较多且平铺，建议按业务阶段用 `with ctx.step_group():` 折叠分组并配清晰中文注释，提升可读性与维护性。"
        )

    if not skip_db_scan and not is_append and steps:
        try:
            diag = static_diagnose_workflow(
                WorkflowCreate(
                    name="draft",
                    steps=steps,
                    variables=dict(variables or {}),
                    inputs=list(inputs or []),
                ),
                workflow_id=workflow_id,
                db_override=store,
            )
            for issue in diag.get("issues") or []:
                sev = issue.get("severity")
                code = issue.get("code")
                if sev == "error" or (sev == "warning" and code not in ("MISSING_AI_KEY", "EMPTY_POOL_ITEMS", "EMPTY_APPROVAL_REGION")):
                    step_tag = f"「{issue['step_name']}」" if issue.get("step_name") else ""
                    sugg = f"（建议：{issue['suggestion']}）" if issue.get("suggestion") else ""
                    warnings.append(f"[静态检查/{code}]{step_tag} {issue.get('message', '')}{sugg}")
        except Exception:
            pass

    dedup_warnings: list[str] = []
    seen_w: set[str] = set()
    for w in warnings:
        if w not in seen_w:
            seen_w.add(w)
            dedup_warnings.append(w)
    return errors, dedup_warnings[:20]


def _apply_step_patch_ops(
    steps: list[WorkflowStep],
    operations: list[dict[str, Any]],
) -> tuple[list[WorkflowStep], list[str]]:
    """Apply surgical patch operations to a deep-copied WorkflowStep tree while preserving untouched IDs & metadata."""
    tree = [WorkflowStep.model_validate(s.model_dump()) for s in steps]
    applied: list[str] = []

    def _find_loc(items: list[WorkflowStep], target_id: str) -> tuple[list[WorkflowStep], int] | None:
        for idx, st in enumerate(items):
            if st.id == target_id:
                return items, idx
            if st.children:
                found = _find_loc(st.children, target_id)
                if found:
                    return found
            if st.else_children:
                found = _find_loc(st.else_children, target_id)
                if found:
                    return found
        return None

    def _compile_snippet(snippet: str) -> list[WorkflowStep]:
        code = str(snippet or "").strip()
        if not code:
            raise ValueError("python_code 不能为空")
        ok, new_steps, err, lineno = python_to_steps(code, [])
        if not ok:
            raise ValueError(f"代码片段第 {lineno or '?'} 行语法错误: {err}")
        if not new_steps:
            raise ValueError("代码片段未编译出任何有效步骤")
        return new_steps

    for op_idx, raw_op in enumerate(operations, 1):
        if not isinstance(raw_op, dict):
            raise ValueError(f"第 {op_idx} 条操作必须是对象")
        op = str(raw_op.get("op") or "").strip()
        sid = str(raw_op.get("step_id") or "").strip()

        if op == "append_end":
            new_steps = _compile_snippet(str(raw_op.get("python_code") or ""))
            tree.extend(new_steps)
            applied.append(f"末尾追加 {len(new_steps)} 步")
            continue

        if not sid:
            raise ValueError(f"第 {op_idx} 条操作 ({op}) 缺少 step_id")
        loc = _find_loc(tree, sid)
        if not loc:
            raise ValueError(f"第 {op_idx} 条操作未找到步骤 ID: {sid}")
        parent_list, pos = loc
        target = parent_list[pos]

        if op == "update_params":
            patch_p = raw_op.get("params")
            if not isinstance(patch_p, dict) or not patch_p:
                raise ValueError(f"update_params ({sid}) 需要非空 params 字典")
            target.params = {**(target.params or {}), **patch_p}
            applied.append(f"更新参数 {target.name} ({sid})")
        elif op == "rename":
            new_name = str(raw_op.get("name") or "").strip()[:80]
            if not new_name:
                raise ValueError(f"rename ({sid}) 缺少 name")
            target.name = new_name
            applied.append(f"重命名 {sid} -> {new_name}")
        elif op == "enable":
            target.enabled = True
            applied.append(f"启用 {target.name} ({sid})")
        elif op == "disable":
            target.enabled = False
            applied.append(f"禁用 {target.name} ({sid})")
        elif op == "set_error_policy":
            if raw_op.get("on_error") in ("fail", "continue", "skip_remaining"):
                target.on_error = raw_op["on_error"]
            if raw_op.get("retry_count") is not None:
                target.retry_count = max(0, min(10, int(raw_op["retry_count"])))
            if raw_op.get("retry_interval_ms") is not None:
                target.retry_interval_ms = max(100, min(60000, int(raw_op["retry_interval_ms"])))
            if raw_op.get("delay_before_ms") is not None:
                target.delay_before_ms = max(0, min(60000, int(raw_op["delay_before_ms"])))
            if raw_op.get("delay_after_ms") is not None:
                target.delay_after_ms = max(0, min(60000, int(raw_op["delay_after_ms"])))
            applied.append(f"更新容错策略 {target.name} ({sid})")
        elif op == "delete":
            del parent_list[pos]
            applied.append(f"删除步骤 {target.name} ({sid})")
        elif op == "replace_step":
            new_steps = _compile_snippet(str(raw_op.get("python_code") or ""))
            if len(new_steps) == 1 and new_steps[0].type == target.type:
                new_steps[0].id = target.id
                if target.thumbnail and not new_steps[0].thumbnail:
                    new_steps[0].thumbnail = target.thumbnail
                new_steps[0].breakpoint = target.breakpoint
            parent_list[pos : pos + 1] = new_steps
            applied.append(f"替换步骤 {target.name} ({sid}) -> {len(new_steps)} 步")
        elif op == "insert_before":
            new_steps = _compile_snippet(str(raw_op.get("python_code") or ""))
            parent_list[pos:pos] = new_steps
            applied.append(f"在 {target.name} ({sid}) 前插入 {len(new_steps)} 步")
        elif op == "insert_after":
            new_steps = _compile_snippet(str(raw_op.get("python_code") or ""))
            parent_list[pos + 1 : pos + 1] = new_steps
            applied.append(f"在 {target.name} ({sid}) 后插入 {len(new_steps)} 步")
        elif op == "append_child":
            if target.type not in ("loop", "loop_list", "condition_if", "step_group", "random_choice"):
                raise ValueError(f"步骤 {target.name} ({target.type}) 不是容器步骤，无法 append_child")
            new_steps = _compile_snippet(str(raw_op.get("python_code") or ""))
            if str(raw_op.get("branch") or "then").strip().lower() == "else" and target.type == "condition_if":
                target.else_children.extend(new_steps)
            else:
                target.children.extend(new_steps)
            applied.append(f"向 {target.name} ({sid}) 子步骤追加 {len(new_steps)} 步")
        else:
            raise ValueError(f"不支持的 patch 操作类型: {op}")

    return tree, applied
