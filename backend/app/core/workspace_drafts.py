"""Validate Runo proposals without touching the database or running their steps."""
from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.code_sync import steps_to_python
from app.storage.data_tables import normalize_field_key
from app.models import DataPoolCreate, WorkflowCreate, WorkflowStep


class _Draft(BaseModel):
    # A draft cannot smuggle in rows, relationship config, schedules, hotkeys,
    # existing object IDs or a second, unreviewed script.
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=64)

    @field_validator("name")
    @classmethod
    def valid_name(cls, value: str) -> str:
        if not value.isprintable() or "{{" in value or "}}" in value:
            raise ValueError("名称不能包含控制字符或变量占位符")
        return value


class DraftField(_Draft):
    field_key: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
    field_type: Literal["text", "number", "boolean", "select", "multi_select", "json"] = "text"


class TableDraft(_Draft):
    description: str = Field(default="", max_length=300)
    mode: Literal["consume_once", "cycle", "random"] = "consume_once"
    fields: list[DraftField] = Field(min_length=1, max_length=30)

    @field_validator("fields")
    @classmethod
    def unique_fields(cls, fields: list[DraftField]) -> list[DraftField]:
        names, keys = set(), set()
        for field in fields:
            name, key = field.name.casefold(), field.field_key.casefold()
            if name in names or normalize_field_key(key, keys) != key:
                raise ValueError("字段名和引用键应各自唯一，不能使用保留键 _id 或 _pool_id")
            names.add(name)
        return fields

    def to_create(self) -> DataPoolCreate:
        return DataPoolCreate.model_validate(self.model_dump())


def walk_steps(steps: list[WorkflowStep]) -> Iterator[WorkflowStep]:
    for step in steps:
        yield step
        yield from walk_steps(step.children)
        yield from walk_steps(step.else_children)


def validate_step_count(steps: list[WorkflowStep]) -> int:
    if not steps:
        raise ValueError("未能解析出任何可执行步骤，请确保使用 ctx.* SDK 编写")
    if len(steps) > 60:
        raise ValueError(f"顶层步骤过多 ({len(steps)} > 60)，请拆分或使用子流程/循环")
    count = sum(1 for _ in walk_steps(steps))
    if count > 120:
        raise ValueError(f"总步骤数过大 ({count} > 120)，请拆分为子流程")
    return count


_ROW_FIELD = re.compile(r"\{\{\s*([^\s.{}]+)\s*\.\s*([^\s.{}]+)\s*(?:\.|\}\})")


def _check_loop_fields(steps: list[WorkflowStep], variable: str, allowed: set[str]) -> None:
    """Validate direct {{row.column}} references without resolving templates or reading any rows."""
    def check(value: Any):
        if isinstance(value, str):
            for root, column in _ROW_FIELD.findall(value):
                if root == variable and column not in allowed:
                    raise ValueError(f"新表没有字段「{column[:64]}」，请核对循环中的引用键")
        elif isinstance(value, (dict, list)):
            for child in value.values() if isinstance(value, dict) else value:
                check(child)

    for step in steps:
        check(step.params)
        if step.type in ("loop", "loop_list"):
            default = "card_text" if step.type == "loop_list" else (
                "row" if step.params.get("loop_mode") == "data_pool" else "item"
            )
            if str(step.params.get("item_var") or default).strip() == variable:
                continue  # A nested loop shadows the outer variable.
        _check_loop_fields(step.children, variable, allowed)
        _check_loop_fields(step.else_children, variable, allowed)


def check_table_reference(table: TableDraft, steps: list[WorkflowStep]) -> None:
    keys = {field.field_key for field in table.fields}
    linked = False
    for step in walk_steps(steps):
        params = step.params
        if params.get("pool_name") != table.name:
            continue
        if step.type == "loop" and params.get("loop_mode") == "data_pool":
            if params.get("reliable_consume") and table.mode != "consume_once":
                raise ValueError("可靠消费循环只能使用一次消费数据表")
            variable = str(params.get("item_var") or "row").strip()
            allowed = keys | {f.name for f in table.fields} | {"_id", "_pool_id"}
            _check_loop_fields(step.children, variable, allowed)
        elif step.type in ("pool_push", "pool_update"):
            cells = params.get("cells")
            if not isinstance(cells, dict) or not cells or not keys.issuperset(cells):
                raise ValueError("写入新表时请使用已定义的字段键和 cells 对象")
        elif step.type == "pool_find":
            if not isinstance(params.get("field_key"), str) or params["field_key"] not in keys:
                raise ValueError("流程查询的字段键不在新表内")
        elif step.type != "pool_pop":
            continue
        linked = True
    if not linked:
        raise ValueError("流程未引用新表，请核对流程中的数据池名称")


class WorkflowDraft(_Draft):
    description: str = Field(default="", max_length=500)
    steps: list[WorkflowStep] = Field(min_length=1, max_length=60)

    @field_validator("steps")
    @classmethod
    def valid_steps(cls, steps: list[WorkflowStep]) -> list[WorkflowStep]:
        validate_step_count(steps)
        ids = set()
        for step in walk_steps(steps):
            if not step.type.strip() or not re.fullmatch(r"[\w-]+", step.id, re.ASCII) or step.id in ids:
                raise ValueError("步骤类型不能为空，步骤标识必须有效且唯一")
            ids.add(step.id)
        return steps

    def to_create(self) -> WorkflowCreate:
        try:
            code = steps_to_python(self.steps)
            ast.parse(code)
        except (ValueError, TypeError, SyntaxError, OverflowError) as exc:
            raise ValueError("流程步骤无法转换为有效脚本，请检查步骤参数") from exc
        return WorkflowCreate(name=self.name, description=self.description, steps=self.steps, script_code=code)


class SaveDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    table_draft: TableDraft | None = None
    workflow: WorkflowDraft | None = None

    @model_validator(mode="after")
    def validate_bundle(self):
        if not (self.table_draft or self.workflow):
            raise ValueError("请提供数据表或流程草稿")
        if self.table_draft and self.workflow:
            check_table_reference(self.table_draft, self.workflow.steps)
        return self
