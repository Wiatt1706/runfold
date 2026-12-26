"""Convert a pool snapshot to a table without dereferencing vault secrets."""
from __future__ import annotations

import json
from typing import Any

from app.core.xlsx_engine import table_xlsx_bytes


def _display(value: Any) -> Any:
    if isinstance(value, list):
        return ", ".join(str(_display(v)) for v in value if v is not None)
    if isinstance(value, dict):
        if "label" in value and "id" in value:
            return value["label"]
        if "masked" in value and "key" in value:
            return value["key"]
        return json.dumps(value, ensure_ascii=False)
    return value


def _cell(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False)
    # Excel keeps at most 15 significant digits for numeric cells.
    if isinstance(value, int) and abs(value) >= 10**15:
        value = str(value)
    if isinstance(value, str) and len(value) > 32767:
        raise ValueError("单元格超过 Excel 长度限制，请导出 JSON / Cell too long for Excel. Export JSON instead.")
    return value


def pool_excel(pool: dict[str, Any], *, english: bool) -> bytes:
    fields, items = pool["fields"], pool["items"]
    headers = [f["name"] for f in fields]
    known = {key for f in fields for key in (f["name"], f["field_key"])}
    extra = dict.fromkeys(k for item in items if isinstance(item["value"], dict)
                          for k in item["value"] if k not in known)
    headers.extend(extra)

    def add_header(name: str) -> None:
        label, index = name, 1
        while label in headers:
            index += 1
            label = f"{name} ({index})"
        headers.append(label)

    raw_column = not headers or any(not isinstance(it["value"], dict) for it in items)
    if raw_column:
        add_header("Content" if english else "数据内容")
    add_header("Record #" if english else "记录序号")
    add_header("Queue status" if english else "队列状态")
    add_header("Created at" if english else "创建时间")
    add_header("Updated at" if english else "修改时间")
    add_header("Consumed at" if english else "取用时间")
    if len(headers) > 16384 or len(items) >= 1048576:
        raise ValueError("超过 Excel 行列限制，请导出 JSON / Table too large for Excel. Export JSON instead.")
    statuses = {"available": "可用", "consumed": "已使用", "claimed": "处理中", "review": "待核对"}
    rows = [headers]
    for item in items:
        raw = item["value"]
        values = raw if isinstance(raw, dict) else {}
        resolved = item.get("resolved", {})
        row = []
        for field in fields:
            key = field["field_key"]
            value = values.get(key, values.get(field["name"]))
            if key in resolved:
                value = _display(resolved[key])
            elif field["field_type"] == "multi_select":
                value = _display(value)
            row.append(_cell(value))
        row.extend(_cell(values.get(k)) for k in extra)
        if raw_column:
            row.append(None if isinstance(raw, dict) else _cell(raw))
        status = item["status"]
        row.extend([item["seq"], status if english else statuses.get(status, status)])
        row.extend([item["created_at"], item["updated_at"], item.get("consumed_at")])
        rows.append(row)
    return table_xlsx_bytes(pool["name"], rows)
