"""
Unified list-item filter engine for the `loop_list` (遍历列表卡片 / 动态元素循环) step.

Shared by three call sites so configuration-time preview and runtime behaviour can NEVER drift:
  - `runner._execute_loop_list`  (runtime: only matching items enter the loop)
  - `/api/tools/list/preview`    (config-time: which items pass / which are filtered out)
  - pickers / highlight overlays (show pass vs. filtered-out items in different colours)

Filter spec (stored in step params, all values already template-rendered by the runner):
    {
      "enabled": true,
      "logic": "all",                       # all = 全部满足 (AND) | any = 任一满足 (OR)
      "conditions": [
        {"field": "text", "op": "contains", "value": "在线"},
        {"field": "attr:data-status", "op": "equals", "value": "1"}
      ]
    }
"""
from __future__ import annotations

import re
from typing import Any, Optional

# ── Operators ────────────────────────────────────────────────────────────────────────────────
# Keys are the stable wire values; values are the UI labels.
OP_LABELS: dict[str, str] = {
    "contains": "包含",
    "not_contains": "不包含",
    "equals": "等于",
    "not_equals": "不等于",
    "starts_with": "开头是",
    "ends_with": "结尾是",
    "contains_any": "包含任一词 (逗号分隔)",
    "contains_all": "同时包含全部词 (逗号分隔)",
    "not_contains_any": "均不包含 (逗号分隔)",
    "regex": "匹配正则",
    "not_empty": "非空",
    "is_empty": "为空",
    "gt": "数值 >",
    "gte": "数值 ≥",
    "lt": "数值 <",
    "lte": "数值 ≤",
}

NO_VALUE_OPS = {"not_empty", "is_empty"}

# Fields per source mode — kept here so API/UI/runtime agree on what can be filtered.
FIELDS_BY_MODE: dict[str, list[dict[str, str]]] = {
    "web_cards": [
        {"value": "text", "label": "卡片文本"},
        {"value": "href", "label": "链接 href"},
        {"value": "id", "label": "元素标识 (id / data-id / data-key)"},
        {"value": "index", "label": "序号 (从 1 开始)"},
        {"value": "attr:", "label": "自定义属性 (attr:属性名)"},
    ],
    "uia_items": [
        {"value": "text", "label": "控件文本"},
        {"value": "name", "label": "控件名称 Name"},
        {"value": "automation_id", "label": "AutomationId"},
        {"value": "control_type", "label": "控件类型"},
        {"value": "class_name", "label": "类名 ClassName"},
        {"value": "index", "label": "序号 (从 1 开始)"},
    ],
    "ocr_items": [
        {"value": "text", "label": "命中文字"},
        {"value": "card_text", "label": "卡片摘要文字"},
        {"value": "index", "label": "序号 (从 1 开始)"},
    ],
    "image_items": [
        {"value": "card_text", "label": "卡片摘要文字"},
        {"value": "index", "label": "序号 (从 1 开始)"},
    ],
    "grid_step": [
        {"value": "card_text", "label": "卡片摘要文字"},
        {"value": "index", "label": "序号 (从 1 开始)"},
    ],
}

_NUM_RE = re.compile(r"[-+]?\d[\d,]*\.?\d*")


def _to_text(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, bool):
        return "true" if val else "false"
    return str(val)


def _to_number(val: Any) -> Optional[float]:
    """Extract the first number from a value (`1,234.5 元` -> 1234.5); None when not numeric."""
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return float(val)
    txt = _to_text(val).strip()
    if not txt:
        return None
    m = _NUM_RE.search(txt)
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", ""))
    except Exception:
        return None


def normalize_filter(spec: Any) -> dict[str, Any]:
    """Accept dict / list / None / JSON-ish garbage and return a clean spec (never raises)."""
    if spec is None:
        return {"enabled": False, "logic": "all", "conditions": []}

    if isinstance(spec, str):
        txt = spec.strip()
        if not txt:
            return {"enabled": False, "logic": "all", "conditions": []}
        try:
            import json

            spec = json.loads(txt)
        except Exception:
            return {"enabled": False, "logic": "all", "conditions": []}

    conditions_raw: Any = []
    enabled = True
    logic = "all"
    if isinstance(spec, list):
        conditions_raw = spec
    elif isinstance(spec, dict):
        conditions_raw = spec.get("conditions") or spec.get("rules") or []
        enabled = bool(spec.get("enabled", True))
        logic = "any" if str(spec.get("logic") or "all").strip().lower() == "any" else "all"
    else:
        return {"enabled": False, "logic": "all", "conditions": []}

    conditions: list[dict[str, Any]] = []
    if isinstance(conditions_raw, list):
        for raw in conditions_raw:
            if not isinstance(raw, dict):
                continue
            field = _to_text(raw.get("field") or "text").strip() or "text"
            op = _to_text(raw.get("op") or "contains").strip().lower() or "contains"
            if op not in OP_LABELS:
                op = "contains"
            value = raw.get("value")
            if op in NO_VALUE_OPS:
                value = ""
            else:
                if _to_text(value).strip() == "":
                    # Ignore unfinished blank condition rows so they never corrupt `logic="any"` into matching everything
                    continue
            conditions.append(
                {
                    "field": field,
                    "op": op,
                    "value": "" if value is None else value,
                    "case_sensitive": bool(raw.get("case_sensitive", False)),
                }
            )

    if not conditions:
        enabled = False
    return {"enabled": enabled, "logic": logic, "conditions": conditions}


def item_field(item: dict[str, Any], field: str, fallback_index: int = 0) -> str:
    """Read one filterable field from a normalized list item (web / UIA / OCR / image / grid)."""
    f = (field or "text").strip()
    if f.startswith("attr:"):
        attr_name = f[5:].strip()
        attrs = item.get("attrs")
        if isinstance(attrs, dict):
            return _to_text(attrs.get(attr_name))
        return _to_text(item.get(attr_name))
    if f == "id":
        return _to_text(item.get("did") or item.get("id") or item.get("automation_id"))
    if f == "index":
        idx = item.get("index")
        if idx is None:
            idx = fallback_index
        try:
            return str(int(idx) + 1)
        except Exception:
            return _to_text(idx)
    if f in ("text", "card_text"):
        val = item.get(f)
        if val in (None, ""):
            val = item.get("text") if f == "card_text" else item.get("card_text")
        return _to_text(val)
    return _to_text(item.get(f))


def eval_condition(item: dict[str, Any], cond: dict[str, Any], fallback_index: int = 0) -> bool:
    op = str(cond.get("op") or "contains").strip().lower()
    raw_val = item_field(item, str(cond.get("field") or "text"), fallback_index=fallback_index)
    target = _to_text(cond.get("value"))
    case_sensitive = bool(cond.get("case_sensitive", False))

    sval = raw_val if case_sensitive else raw_val.lower()
    stgt = target if case_sensitive else target.lower()
    sval_norm = re.sub(r"\s+", " ", sval).strip()
    stgt_norm = re.sub(r"\s+", " ", stgt).strip()

    if op == "not_empty":
        return bool(sval_norm)
    if op == "is_empty":
        return not bool(sval_norm)
    if op == "contains":
        return bool(stgt_norm) and stgt_norm in sval_norm
    if op == "not_contains":
        return (not stgt_norm) or (stgt_norm not in sval_norm)
    if op == "equals":
        return sval_norm == stgt_norm
    if op == "not_equals":
        return sval_norm != stgt_norm
    if op == "starts_with":
        return bool(stgt_norm) and sval_norm.startswith(stgt_norm)
    if op == "ends_with":
        return bool(stgt_norm) and sval_norm.endswith(stgt_norm)
    if op in ("contains_any", "contains_all", "not_contains_any"):
        words = [w.strip() for w in re.split(r"[,，、;|/\n]+", target) if w.strip()]
        if not words:
            return op == "not_contains_any"
        cmp_words = words if case_sensitive else [w.lower() for w in words]
        if op == "contains_all":
            return all(w in sval_norm for w in cmp_words)
        hit = any(w in sval_norm for w in cmp_words)
        return hit if op == "contains_any" else not hit
    if op == "regex":
        if not target:
            return False
        try:
            flags = 0 if case_sensitive else re.IGNORECASE
            return re.search(target, raw_val, flags) is not None
        except re.error:
            return False
    if op in ("gt", "gte", "lt", "lte"):
        a, b = _to_number(raw_val), _to_number(target)
        if a is None or b is None:
            return False
        if op == "gt":
            return a > b
        if op == "gte":
            return a >= b
        if op == "lt":
            return a < b
        return a <= b
    return True


def eval_filter(spec: Any, item: dict[str, Any], fallback_index: int = 0) -> tuple[bool, str]:
    """Return `(passed, reason)`; an empty/disabled filter always passes."""
    norm = normalize_filter(spec)
    if not norm["enabled"] or not norm["conditions"]:
        return True, ""
    results = [eval_condition(item, c, fallback_index=fallback_index) for c in norm["conditions"]]
    passed = all(results) if norm["logic"] == "all" else any(results)
    return passed, describe_filter(norm)


def split_items(items: list[dict[str, Any]], spec: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split normalized items into `(passed, rejected)` preserving original order."""
    norm = normalize_filter(spec)
    if not norm["enabled"] or not norm["conditions"]:
        return list(items), []
    passed: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for i, it in enumerate(items):
        ok, _ = eval_filter(norm, it, fallback_index=i)
        (passed if ok else rejected).append(it)
    return passed, rejected


def describe_filter(spec: Any) -> str:
    """Human-readable one-line description used in run logs and tooltips."""
    norm = normalize_filter(spec)
    if not norm["enabled"] or not norm["conditions"]:
        return ""
    joiner = " 且 " if norm["logic"] == "all" else " 或 "
    parts: list[str] = []
    for c in norm["conditions"]:
        label = OP_LABELS.get(c["op"], c["op"])
        field = c["field"]
        if c["op"] in NO_VALUE_OPS:
            parts.append(f"{field} {label}")
        else:
            parts.append(f"{field} {label} 「{_to_text(c.get('value'))[:24]}」")
    return joiner.join(parts)


def fields_for_mode(source_mode: str) -> list[dict[str, str]]:
    return FIELDS_BY_MODE.get((source_mode or "web_cards").strip(), FIELDS_BY_MODE["web_cards"])
