"""Platform tool registry allowing AI agents to inspect context, manage multidimensional tables, schedules, and compile workflows."""
from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urlsplit

from pydantic import ValidationError

from app.core.code_sync import python_to_steps, steps_to_python
from app.core.diagnostics import diagnose_workflow as static_diagnose_workflow
from app.core.rehearsal import preview_workflow
from app.core.runner import broadcaster, runner
from app.core.scheduler import preview_cron_times, schedule_manager, validate_schedule
from app.core.trace_distiller import (
    distill_execution_trace,
    get_recent_execution_traces,
    inspect_live_browser_page,
    record_execution_trace,
    verify_web_selector_over_cdp,
)
from app.core.workspace_drafts import TableDraft, WorkflowDraft, check_table_reference, validate_step_count
from app.database import db
from app.models import (
    DataFieldCreate,
    DataPoolCreate,
    DataPoolUpdate,
    DataViewCreate,
    FieldType,
    ScheduleCreate,
    ScheduleUpdate,
    ViewFilterRule,
    ViewSortRule,
    WorkflowCreate,
    WorkflowInput,
    WorkflowOutput,
    WorkflowSettings,
    WorkflowStep,
)

VALID_FIELD_TYPES: set[str] = {
    "text", "number", "boolean", "select", "multi_select",
    "secret_ref", "link", "lookup", "rollup", "json",
}

ARCHITECT_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "list_tables",
            "description": "查看当前系统已有的所有多维表格/数据池名称、模式、行数和字段结构（Schema）。在创建新表或引用表前优先调用。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_table_rows",
            "description": "查看指定多维表格的行数据，支持按关键词、状态、视图、分页筛选，便于了解真实字段值与剩余任务。",
            "parameters": {
                "type": "object",
                "properties": {
                    "table_name": {"type": "string", "description": "多维表名称或 ID"},
                    "limit": {"type": "integer", "description": "返回前几条，默认 5，最多 20"},
                    "page": {"type": "integer", "description": "页码，从 1 开始"},
                    "query": {"type": "string", "description": "可选：全文检索关键字"},
                    "status": {"type": "string", "enum": ["available", "consumed", "claimed", "review"], "description": "可选：按行状态筛选"},
                    "view_id": {"type": "string", "description": "可选：按指定视图 ID 过滤"},
                },
                "required": ["table_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "find_table_rows",
            "description": "按精确字段条件检索多维数据池记录（支持 eq/neq/contains/gt/lt/is_empty 等操作符），适合核查去重台账或查找特定行 ID。",
            "parameters": {
                "type": "object",
                "properties": {
                    "table_name": {"type": "string", "description": "多维表名称或 ID"},
                    "field_key": {"type": "string", "description": "字段 field_key 或列名"},
                    "value": {"type": "string", "description": "匹配值（is_empty/not_empty 时可留空）"},
                    "op": {
                        "type": "string",
                        "enum": ["eq", "neq", "contains", "not_contains", "gt", "lt", "is_empty", "not_empty"],
                        "description": "比较操作符，默认 eq",
                    },
                    "status": {"type": "string", "enum": ["available", "consumed", "claimed", "review"], "description": "可选：状态过滤"},
                    "limit": {"type": "integer", "description": "最多返回条数，默认 10，最多 20"},
                },
                "required": ["table_name", "field_key"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_table",
            "description": "创建一个新的多维表格（支持字段 Schema、单选/多选选项与初始行数据）。适合存储任务队列（如目标关键词+话术）或去重/线索台账。",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "数据表名称，简洁清晰"},
                    "description": {"type": "string", "description": "用途说明"},
                    "mode": {
                        "type": "string",
                        "enum": ["consume_once", "cycle", "random"],
                        "description": "consume_once=用完即消(适合待处理任务/黑名单台账)，cycle=循环复用(适合配置/账号列表)，random=随机抽取",
                    },
                    "fields": {
                        "type": "array",
                        "description": "字段列定义列表",
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string", "description": "显示列名，如 关键词"},
                                "field_key": {"type": "string", "description": "英文/拼音模板引用键，如 keyword（供 {{row.keyword}} 使用）"},
                                "field_type": {
                                    "type": "string",
                                    "enum": ["text", "number", "boolean", "select", "multi_select", "json"],
                                },
                                "options": {
                                    "type": "array",
                                    "description": "可选：select / multi_select 的候选选项列表（字符串数组）",
                                    "items": {"type": "string"},
                                },
                            },
                            "required": ["name", "field_key"],
                        },
                    },
                    "initial_rows": {
                        "type": "array",
                        "description": "初始行对象列表，key 使用对应 field_key",
                        "items": {"type": "object"},
                    },
                },
                "required": ["name", "mode", "fields"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_table_rows",
            "description": "向已有或刚创建的多维表格追加多行数据（key 请严格匹配表的 field_key）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "table_name": {"type": "string", "description": "目标多维表名称或 ID"},
                    "rows": {
                        "type": "array",
                        "description": "待追加的行对象数组",
                        "items": {"type": "object"},
                    },
                },
                "required": ["table_name", "rows"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_table_row",
            "description": "修改多维数据池中指定行的单元格值或状态（available/consumed）。先用 get_table_rows 或 find_table_rows 获取 row_id。",
            "parameters": {
                "type": "object",
                "properties": {
                    "table_name": {"type": "string", "description": "目标多维表名称或 ID"},
                    "row_id": {"type": "string", "description": "行 ID（item_...）"},
                    "cells": {"type": "object", "description": "可选：要更新的字段字典 {field_key: value}"},
                    "status": {"type": "string", "enum": ["available", "consumed"], "description": "可选：变更行消费状态"},
                },
                "required": ["table_name", "row_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_table_schema",
            "description": "演进已有多维数据池结构：新增字段列（add_field）、修改表名/描述/消费模式（update_meta）或创建筛选排序视图（create_view）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "table_name": {"type": "string", "description": "目标多维表名称或 ID"},
                    "action": {"type": "string", "enum": ["add_field", "update_meta", "create_view"]},
                    "field_name": {"type": "string", "description": "add_field 时的显示列名"},
                    "field_key": {"type": "string", "description": "add_field 时的英文/拼音 field_key"},
                    "field_type": {"type": "string", "enum": ["text", "number", "boolean", "select", "multi_select", "json"]},
                    "options": {"type": "array", "items": {"type": "string"}, "description": "select/multi_select 选项"},
                    "new_name": {"type": "string", "description": "update_meta 时的新表名"},
                    "description": {"type": "string", "description": "update_meta 时的新描述"},
                    "mode": {"type": "string", "enum": ["consume_once", "cycle", "random"], "description": "update_meta 时的消费模式"},
                    "view_name": {"type": "string", "description": "create_view 时的视图名称"},
                    "view_type": {"type": "string", "enum": ["grid", "kanban"], "description": "视图类型，默认 grid"},
                    "filters": {
                        "type": "array",
                        "description": "筛选条件 [{field, op, value}]",
                        "items": {
                            "type": "object",
                            "properties": {
                                "field": {"type": "string"},
                                "op": {"type": "string", "enum": ["eq", "neq", "contains", "not_contains", "gt", "lt", "is_empty", "not_empty"]},
                                "value": {"type": "string"},
                            },
                            "required": ["field"],
                        },
                    },
                    "sorts": {
                        "type": "array",
                        "description": "排序规则 [{field, direction}]",
                        "items": {
                            "type": "object",
                            "properties": {
                                "field": {"type": "string"},
                                "direction": {"type": "string", "enum": ["asc", "desc"]},
                            },
                            "required": ["field"],
                        },
                    },
                },
                "required": ["table_name", "action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "manage_table_rows",
            "description": "批量维护数据池行：重置全部已消费为可用（reset_all）、清理已消费行（clear_consumed）或删除指定 row_ids（delete_rows）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "table_name": {"type": "string", "description": "目标多维表名称或 ID"},
                    "action": {"type": "string", "enum": ["reset_all", "clear_consumed", "delete_rows"]},
                    "row_ids": {"type": "array", "items": {"type": "string"}, "description": "delete_rows 时的行 ID 列表"},
                },
                "required": ["table_name", "action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "link_tables",
            "description": "在两个多维表格之间建立双向关联列（Relation/Link），实现跨表关联与引用（例如：线索台账关联车型话术表、账号表关联代理IP表）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "src_table": {"type": "string", "description": "源数据表名称或 ID"},
                    "field_name": {"type": "string", "description": "关联列显示名称，如 关联车型"},
                    "field_key": {"type": "string", "description": "关联列键名，如 car_ref"},
                    "target_table": {"type": "string", "description": "目标关联表名称或 ID"},
                    "allow_multiple": {"type": "boolean", "description": "是否允许多选关联，默认 false"},
                },
                "required": ["src_table", "field_name", "target_table"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_workflows",
            "description": "列出已有工作流名称、ID 和简介，便于判断是新建、复用还是调用子流程。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_workflow_detail",
            "description": "读取指定已有工作流的完整 Python SDK 代码与步骤概况，便于在此基础上改造或升级流程。",
            "parameters": {
                "type": "object",
                "properties": {
                    "workflow_id_or_name": {"type": "string", "description": "工作流 ID 或精确名称"},
                },
                "required": ["workflow_id_or_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_schedules",
            "description": "列出当前已配置的定时任务。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_subworkflow",
            "description": (
                "创建一个独立、可复用的子流程并保存到系统，返回其 workflow_id。"
                "当需要把复杂逻辑拆分为子流程（或用户要求生成子流程并供当前流程调用）时先调用此工具，"
                "随后在主流程脚本里用 `ctx.call_workflow('<workflow_id>', {...})` 调用它。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "子流程名称"},
                    "description": {"type": "string", "description": "子流程功能说明"},
                    "python_code": {"type": "string", "description": "子流程的 ctx.* Python SDK 代码"},
                    "inputs": {
                        "type": "array",
                        "description": "可选：输入参数契约 [{key, type, required, desc}]",
                        "items": {
                            "type": "object",
                            "properties": {
                                "key": {"type": "string"},
                                "type": {"type": "string", "enum": ["string", "number", "boolean", "json", "any"]},
                                "required": {"type": "boolean"},
                                "desc": {"type": "string"},
                            },
                            "required": ["key"],
                        },
                    },
                    "outputs": {
                        "type": "array",
                        "description": "可选：输出变量契约 [{key, desc}]",
                        "items": {
                            "type": "object",
                            "properties": {
                                "key": {"type": "string"},
                                "desc": {"type": "string"},
                            },
                            "required": ["key"],
                        },
                    },
                },
                "required": ["name", "python_code"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "compile_workflow_script",
            "description": (
                "把使用 Runfold Python SDK (ctx.*) 编写的自动化脚本编译校验为可视化步骤树，并运行静态诊断与架构自审。"
                "支持一并声明 variables（默认参数）、inputs/outputs（复用契约）和 settings（防风控/节奏设置），让生成的流程无需改代码即可直接复用。"
                "apply_mode：append_current=仅追加新步骤到当前绑定流程末尾/选中位置；replace_current=替换当前绑定流程（保留已有步骤元信息）；create_new=新建独立流程。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "工作流名称（最多48字）"},
                    "description": {"type": "string", "description": "工作流简述（说明用途、前提与产出）"},
                    "python_code": {"type": "string", "description": "ctx.* Python SDK 代码（每步前加简短中文 `# 步骤名` 注释便于用户阅读）"},
                    "apply_mode": {
                        "type": "string",
                        "enum": ["auto", "replace_current", "append_current", "create_new"],
                        "description": "auto=有绑定流程时默认更新当前流程，无绑定流程时新建",
                    },
                    "variables": {
                        "type": "object",
                        "description": "可选：工作流默认变量字典（如 {'target_url': '...', 'keyword': '...', 'max_count': 20}），让用户可在面板直接改参复用",
                    },
                    "inputs": {
                        "type": "array",
                        "description": "可选：输入参数契约 [{key, type, required, default, desc}]",
                        "items": {
                            "type": "object",
                            "properties": {
                                "key": {"type": "string"},
                                "type": {"type": "string", "enum": ["string", "number", "boolean", "json", "any"]},
                                "required": {"type": "boolean"},
                                "default": {},
                                "desc": {"type": "string"},
                            },
                            "required": ["key"],
                        },
                    },
                    "outputs": {
                        "type": "array",
                        "description": "可选：输出变量契约 [{key, desc}]",
                        "items": {
                            "type": "object",
                            "properties": {
                                "key": {"type": "string"},
                                "desc": {"type": "string"},
                            },
                            "required": ["key"],
                        },
                    },
                    "settings": {
                        "type": "object",
                        "description": "可选：运行设置片段（如 stealth_level, human_level, web_action_interval_ms, web_action_limit, web_stop_text, assist_on_error）",
                    },
                },
                "required": ["name", "python_code"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "patch_workflow_steps",
            "description": (
                "对已有工作流进行精准局部修补（增/删/改参数/重命名/启停/重试策略/插入步骤），无需整篇重写源码，"
                "完整保留未改动步骤的 ID、截图缩略图、断点与配置；即使原流程很长也可安全编辑。"
                "先通过 get_workflow_detail 或上下文确认 step_id。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "workflow_id": {"type": "string", "description": "可选：目标工作流 ID 或精确名称；留空时默认当前绑定流程或本轮已编译草稿"},
                    "operations": {
                        "type": "array",
                        "description": "按顺序执行的原子修补操作列表",
                        "items": {
                            "type": "object",
                            "properties": {
                                "op": {
                                    "type": "string",
                                    "enum": [
                                        "update_params", "rename", "enable", "disable",
                                        "set_error_policy", "delete", "replace_step",
                                        "insert_before", "insert_after", "append_child", "append_end",
                                    ],
                                },
                                "step_id": {"type": "string", "description": "目标步骤 ID（除 append_end 外必填）"},
                                "params": {"type": "object", "description": "update_params 时要合并的新参数键值对"},
                                "name": {"type": "string", "description": "rename 时的新步骤名称"},
                                "python_code": {"type": "string", "description": "replace_step/insert_before/insert_after/append_child/append_end 时的 ctx.* 代码片段"},
                                "branch": {"type": "string", "enum": ["then", "else"], "description": "append_child 对 condition_if 有效，默认 then"},
                                "on_error": {"type": "string", "enum": ["fail", "continue", "skip_remaining"]},
                                "retry_count": {"type": "integer"},
                                "retry_interval_ms": {"type": "integer"},
                                "delay_before_ms": {"type": "integer"},
                                "delay_after_ms": {"type": "integer"},
                            },
                            "required": ["op"],
                        },
                    },
                    "name": {"type": "string", "description": "可选：更新工作流名称"},
                    "description": {"type": "string", "description": "可选：更新工作流描述"},
                    "variables": {"type": "object", "description": "可选：合并/更新默认变量"},
                    "inputs": {"type": "array", "items": {"type": "object"}, "description": "可选：更新输入契约"},
                    "outputs": {"type": "array", "items": {"type": "object"}, "description": "可选：更新输出契约"},
                    "settings": {"type": "object", "description": "可选：合并运行设置"},
                },
                "required": ["operations"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "plan_schedule",
            "description": (
                "根据用户语境规划或创建定时任务。当用户提到每天/每小时/工作日/定时执行时调用。"
                "若同时生成了新工作流草稿尚未保存，workflow_id 可留空，系统会在保存工作流时自动创建；"
                "若指定已有工作流 ID 或精确名称且 create_now=true，则直接落库创建并启用/同步调度器。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "定时任务名称"},
                    "trigger_type": {"type": "string", "enum": ["cron", "interval", "once"]},
                    "cron_expr": {"type": "string", "description": "5位标准 Cron，如 '0 9 * * *' 表示每天9点，'0 9 * * 1-5' 表示工作日9点"},
                    "interval_seconds": {"type": "integer", "description": "interval 模式下的间隔秒数（>=5）"},
                    "run_at": {"type": "string", "description": "once 模式下的 ISO 时间（需为未来时间）"},
                    "enabled": {"type": "boolean", "description": "是否立即启用，默认 false（明确要求立即开启时可传 true）"},
                    "workflow_id": {"type": "string", "description": "要绑定的已有工作流 ID 或精确名称，新建草稿可留空"},
                    "variables": {"type": "object", "description": "可选：该定时任务触发时覆盖的工作流变量"},
                    "prevent_overlap": {"type": "boolean", "description": "防重叠运行，默认 true"},
                    "max_retries": {"type": "integer", "description": "失败自动重试次数，默认 0"},
                    "timezone": {"type": "string", "description": "可选：IANA 时区名（如 Asia/Shanghai），留空使用本机时区"},
                    "catch_up_missed": {"type": "boolean", "description": "可选：应用启动时若错过最近一次触发，则自动补跑一次（最多 24 小时内）"},
                    "create_now": {"type": "boolean", "description": "绑定已有工作流时传 true 立即落库创建"},
                },
                "required": ["name", "trigger_type"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_schedule",
            "description": "修改已有定时任务：开启/暂停（enabled）、调整 Cron/间隔/一次性时间、修改防重叠或运行覆盖变量，并立即同步调度器。",
            "parameters": {
                "type": "object",
                "properties": {
                    "schedule_id_or_name": {"type": "string", "description": "定时任务 ID 或精确名称"},
                    "name": {"type": "string"},
                    "enabled": {"type": "boolean"},
                    "trigger_type": {"type": "string", "enum": ["cron", "interval", "once"]},
                    "cron_expr": {"type": "string"},
                    "interval_seconds": {"type": "integer"},
                    "run_at": {"type": "string"},
                    "variables": {"type": "object"},
                    "prevent_overlap": {"type": "boolean"},
                    "max_retries": {"type": "integer"},
                    "timezone": {"type": "string"},
                    "catch_up_missed": {"type": "boolean"},
                },
                "required": ["schedule_id_or_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delete_schedule",
            "description": "删除指定的定时任务并从调度器移除。",
            "parameters": {
                "type": "object",
                "properties": {
                    "schedule_id_or_name": {"type": "string", "description": "定时任务 ID 或精确名称"},
                },
                "required": ["schedule_id_or_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "preview_cron",
            "description": "校验 5 位或 6 位 Cron 表达式并计算未来数次触发时间，确保定时时间符合用户预期。",
            "parameters": {
                "type": "object",
                "properties": {
                    "cron_expr": {"type": "string", "description": "Cron 表达式，如 '30 9 * * 1-5'"},
                    "count": {"type": "integer", "description": "预览未来几次，默认 5，最多 10"},
                },
                "required": ["cron_expr"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_schedule_occurrences",
            "description": "查看指定定时任务的近期触发台账（是否按时派发、跳过原因、错过或失败详情）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "schedule_id_or_name": {"type": "string", "description": "定时任务 ID 或精确名称"},
                    "limit": {"type": "integer", "description": "返回最近几条，默认 10，最多 20"},
                },
                "required": ["schedule_id_or_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "start_recording",
            "description": "当用户要求“开始录制/我来演练一遍”时，在本机桌面启动操作录制器并弹出悬浮控制条。",
            "parameters": {
                "type": "object",
                "properties": {
                    "target_workflow_id": {"type": "string", "description": "可选：录制完成后自动追加到的工作流 ID"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "stop_recording",
            "description": "停止当前正在进行的桌面录制，返回录制到的步骤数与 Python SDK 源码供后续抽象优化。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_workflow_dry_run",
            "description": "静态预演已保存工作流的步骤、循环上限和潜在影响。仅检查结构，不运行、排队或生成运行记录。不得将预演描述为执行或验证成功。",
            "parameters": {
                "type": "object",
                "properties": {
                    "workflow_id": {"type": "string", "description": "要预览的工作流 ID"},
                    "max_items": {"type": "integer", "minimum": 1, "maximum": 3, "description": "预览循环项数，默认 1。不会修改实际运行上限。"},
                },
                "required": ["workflow_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_run_report",
            "description": "查询指定运行记录的状态、各步骤量化耗时（step_metrics）、错误日志与失败截图路径，用于自我诊断修复流程。",
            "parameters": {
                "type": "object",
                "properties": {
                    "run_id": {"type": "string", "description": "运行记录 ID"},
                },
                "required": ["run_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "analyze_workflow_metrics",
            "description": "查看指定工作流的历史量化执行统计（每步平均耗时、P95、成功率、重试次数、AI 步数与经验缓存命中率），找出瓶颈并做针对性优化。",
            "parameters": {
                "type": "object",
                "properties": {
                    "workflow_id": {"type": "string", "description": "工作流 ID"},
                },
                "required": ["workflow_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "execute_now",
            "description": (
                "立即在本机网页或桌面执行一次性操作任务（不保存废流程）。"
                "当用户要求马上打开页面、查个信息、点击操作或临时完成某件事，且无需建定时/批量任务时优先使用。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "goal": {"type": "string", "description": "本次要立即完成的目标描述"},
                    "scope": {"type": "string", "enum": ["auto", "web", "desktop"], "description": "执行范围，默认 auto"},
                    "url": {"type": "string", "description": "可选：先打开的 HTTP/HTTPS 网址"},
                    "window_title": {"type": "string", "description": "可选：目标桌面窗口标题关键字"},
                    "max_steps": {"type": "integer", "description": "最大步数预算 (1-20)，默认 10"},
                    "silent_desktop": {"type": "boolean", "description": "桌面操作是否优先后台静默触发，默认 true"},
                    "vision_mode": {"type": "string", "enum": ["structure_first", "always"], "description": "结构优先省成本模式或始终截图，默认 structure_first"},
                    "suggest_name": {"type": "string", "description": "若后续用户想保存为流程时的建议名称"},
                },
                "required": ["goal"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_live_page",
            "description": (
                "只读探测本机浏览器当前打开网页的真实结构（全部标签页列表、URL、标题、按唯一性排序的真实 DOM 选择器与候选列表、自动发现的重复列表卡片、登录态/空数据提示及页面文本摘要）。"
                "编写网页流程或排查「找不到对象」前必须优先调用，切忌凭空猜测选择器。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "cdp_url": {"type": "string", "description": "可选：本机浏览器调试地址，默认 http://127.0.0.1:9222"},
                    "tab_index": {"type": "integer", "description": "可选：指定第几个标签页（从 0 开始）"},
                    "tab_match": {"type": "string", "description": "可选：按标题或 URL 关键字匹配要探测的标签页"},
                    "search_text": {"type": "string", "description": "可选：仅筛出文字/placeholder/aria 包含该关键字的控件"},
                    "max_controls": {"type": "integer", "description": "最多返回多少个控件，默认 72"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "verify_web_selector",
            "description": (
                "在真实打开的本机浏览器里只读试匹配主选择器和候选选择器，返回命中总数、可见数量、是否唯一命中、是否被浮层遮挡及示例文本。"
                "在写入关键 web_click / web_input / loop_list 步骤前调用，彻底杜绝运行时「找不到对象」或误点隐藏元素。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "selector": {"type": "string", "description": "主 CSS / Playwright / XPath 选择器"},
                    "selector_candidates": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "可选：候选兜底选择器数组，将逐一实测并推荐最优唯一命中项",
                    },
                    "tab_index": {"type": "integer", "description": "可选：指定标签页索引"},
                    "tab_match": {"type": "string", "description": "可选：按标题/URL 匹配标签页"},
                    "cdp_url": {"type": "string", "description": "可选：CDP 地址"},
                },
                "required": ["selector"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_browser_status",
            "description": "检测本机 Chrome/Edge 远程调试端口（CDP）是否已连接、可用浏览器路径及当前打开状态。",
            "parameters": {
                "type": "object",
                "properties": {
                    "cdp_url": {"type": "string", "description": "可选：默认 http://127.0.0.1:9222"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "launch_browser_cdp",
            "description": "以远程调试（CDP）模式拉起本机 Chrome 或 Edge 并打开指定网址，便于后续探测真实 DOM 或保留登录态执行网页自动化。",
            "parameters": {
                "type": "object",
                "properties": {
                    "start_url": {"type": "string", "description": "可选：启动后打开的 HTTP/HTTPS 网址"},
                    "channel": {"type": "string", "enum": ["chrome", "msedge"], "description": "浏览器类型，默认 chrome"},
                    "cdp_url": {"type": "string", "description": "可选：CDP 地址，默认 http://127.0.0.1:9222"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_desktop_windows",
            "description": "列出本机当前打开的非 Runfold 桌面应用窗口（hwnd、标题、进程名、是否前景、尺寸），编写桌面自动化或窗体切换前调用。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_desktop_controls",
            "description": (
                "只读探测指定桌面应用窗口内的真实 Windows UIA 控件树（返回真实的 control_name、automation_id、control_type、是否可编辑及坐标），"
                "编写 ctx.uia.click_control / ctx.uia.set_text 前调用，避免猜错控件名导致「找不到对象」。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "window_title": {"type": "string", "description": "可选：目标窗口标题关键字；留空时探测当前前景应用窗口"},
                    "hwnd": {"type": "integer", "description": "可选：精确窗口句柄（从 list_desktop_windows 获取）"},
                    "control_type": {"type": "string", "description": "可选：按控件类型过滤，如 ButtonControl / EditControl"},
                    "search_text": {"type": "string", "description": "可选：按控件名称或 automation_id 关键字过滤"},
                    "max_elements": {"type": "integer", "description": "最多返回控件数，默认 60"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_runtime_status",
            "description": "查看 Runfold 底座实时状态：正在运行的任务、排队队列、桌面占用情况、CDP 浏览器状态与最近 5 次运行概况。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_runs",
            "description": "查询最近的工作流运行记录（含状态、耗时、触发来源、步骤进度、AI Token 消耗与错误摘要）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "workflow_id": {"type": "string", "description": "可选：按工作流 ID 筛选"},
                    "status": {"type": "string", "enum": ["queued", "running", "completed", "failed", "stopped"], "description": "可选：按状态筛选"},
                    "limit": {"type": "integer", "description": "返回条数，默认 10，最多 30"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "diagnose_workflow",
            "description": "对指定已保存工作流或当前已编译草稿执行完整静态体检（检测缺表、缺子流程、空选择器、无效参数、并发通道与健康评分）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "workflow_id_or_name": {"type": "string", "description": "可选：工作流 ID 或名称；留空时优先检查本轮编译草稿或当前绑定流程"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_recent_execution_trace",
            "description": (
                "读取最近通过语音/悬浮输入框直接操控电脑（execute_now）留下的真实操作轨迹及自动蒸馏后的零 AI 确定性 Python 脚本。"
                "当用户先让你直接干活，随后说“把刚才的操作整理成流程 / 沉淀成自动化 / 加上数据池和定时任务”时调用。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "limit": {"type": "integer", "description": "返回最近几条执行记录，默认 3"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "diagnose_failed_run",
            "description": (
                "一键深度诊断最近一次或指定的失败运行记录：自动汇总报错信息、失败步骤、日志尾部、步骤耗时、当前流程源码，"
                "并给出结构化根因分类与确定性修复建议，便于直接调用 compile_workflow_script 热修复。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "run_id": {"type": "string", "description": "可选：运行记录 ID；留空时自动取最近一次失败记录"},
                    "workflow_id": {"type": "string", "description": "可选：按工作流 ID 筛选最近一次失败记录"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_memory",
            "description": "保存用户长期习惯、业务规则或常用默认配置到记忆库（严禁保存密码、密钥或完整表行数据）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "key": {"type": "string", "description": "简短英文或拼音记忆键，如 default_leads_table"},
                    "content": {"type": "string", "description": "记忆规则内容"},
                    "kind": {"type": "string", "enum": ["preference", "rule", "env"], "description": "记忆类型，默认 preference"},
                },
                "required": ["key", "content"],
            },
        },
    },
]


_READ_ONLY_NAMES = {
    "list_tables", "get_table_rows", "find_table_rows",
    "list_workflows", "get_workflow_detail", "diagnose_workflow",
    "list_schedules", "preview_cron", "get_schedule_occurrences",
    "compile_workflow_script", "run_workflow_dry_run",
    "get_run_report", "list_runs", "analyze_workflow_metrics", "get_runtime_status",
    "inspect_live_page", "verify_web_selector", "check_browser_status",
    "list_desktop_windows", "inspect_desktop_controls",
    "get_recent_execution_trace", "diagnose_failed_run",
}
_DRAFT_TABLE_TOOL = {
    "type": "function",
    "function": {
        "name": "propose_table",
        "description": "为本轮对话提议一张空数据表，不写入数据库。field_key 使用简洁的英文或拼音标识符。",
        "parameters": TableDraft.model_json_schema(),
    },
}
_TABLE_NAMES = {
    "list_tables", "get_table_rows", "find_table_rows",
    "create_table", "add_table_rows", "update_table_row",
    "update_table_schema", "manage_table_rows", "link_tables",
}
_ABSTRACT_NAMES = _TABLE_NAMES | {
    "create_subworkflow", "compile_workflow_script", "patch_workflow_steps",
    "list_workflows", "get_workflow_detail", "diagnose_workflow",
    "inspect_live_page", "verify_web_selector", "list_desktop_windows", "inspect_desktop_controls",
}
TABLE_TOOLS = [t for t in ARCHITECT_TOOLS if t["function"]["name"] in _TABLE_NAMES]
ABSTRACT_TOOLS = [t for t in ARCHITECT_TOOLS if t["function"]["name"] in _ABSTRACT_NAMES]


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
    """
    General-purpose architectural self-audit for AI-compiled workflows.
    Returns (blocking_errors, architecture_warnings) so the platform AI catches and fixes
    flaky selectors, missing modal/tab cleanup, opaque python_script regressions, pool schema mismatches,
    wrong approval rejection modes, poor reusability, and zero-AI violations before handing off to the user.
    """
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

    store = db_override or db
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

            # Detect opaque python_script blocks caused by non-literal ctx.* calls (e.g. f-strings)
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

            # Pool schema field-key checks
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

    # Deduplicate warnings while preserving order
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


class ArchitectToolkit:
    """Stateful per-request tool executor that records created/planned platform artifacts."""

    def __init__(
        self, *, allow_mutations: bool = True, has_bound_workflow: bool = False,
        existing_workflow_id: str = "",
        tools: list[dict[str, Any]] | None = None, allow_replace: bool = True,
        stream: Any = None, agent_bridge: Any = None, draft_mode: bool = False,
        user_prompt: str = "",
    ) -> None:
        self.allow_replace = allow_replace
        self.draft_mode = draft_mode
        self.user_prompt = user_prompt
        self.existing_workflow_id = "" if draft_mode else str(existing_workflow_id or "").strip()
        self.allow_mutations = allow_mutations and not draft_mode
        self.has_bound_workflow = has_bound_workflow and not draft_mode
        self.table_draft: TableDraft | None = None
        self.stream = stream
        self.agent_bridge = agent_bridge
        available = ARCHITECT_TOOLS if tools is None else tools
        self.tools = [t for t in available if self.allow_mutations or t["function"]["name"] in _READ_ONLY_NAMES]
        if draft_mode:
            self.tools.append(_DRAFT_TABLE_TOOL)
        self._allowed_names = frozenset(t["function"]["name"] for t in self.tools)
        self.preview: dict[str, Any] | None = None
        self.created_tables: list[dict[str, Any]] = []
        self.updated_tables: list[dict[str, Any]] = []
        self.created_workflows: list[dict[str, Any]] = []
        self.created_schedules: list[dict[str, Any]] = []
        self.updated_schedules: list[dict[str, Any]] = []
        self.planned_schedules: list[dict[str, Any]] = []
        self.saved_memories: list[dict[str, Any]] = []
        self.compiled_workflow: dict[str, Any] | None = None
        self.execution_result: dict[str, Any] | None = None
        self.persist_suggestion: dict[str, Any] | None = None

    def execute(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        # Providers can send undeclared tool calls. Enforce the same scope at dispatch.
        if name not in self._allowed_names:
            return {"ok": False, "error": f"当前模式不支持工具: {name}"}
        if self.preview is not None and name not in _READ_ONLY_NAMES:
            return {"ok": False, "error": "静态预演后不允许执行写入或录制操作"}
        handler = getattr(self, f"_tool_{name}", None)
        if not handler:
            return {"ok": False, "error": f"未知工具: {name}"}
        return handler(args or {})

    def _emit_pool_updated(self, pool_id: str = "") -> None:
        try:
            broadcaster.emit("pool_updated", {"pool_id": pool_id} if pool_id else {})
        except Exception:
            pass

    def _resolve_workflow(self, ident: str) -> Any:
        key = str(ident or "").strip()
        if not key:
            return None
        wf = db.get_workflow(key)
        if not wf and self.draft_mode:
            target = next((w["id"] for w in db.mobile_workflows() if w["name"] == key), None)
            wf = db.get_workflow(target) if target else None
        elif not wf:
            wf = next((w for w in db.list_workflows() if w.name == key), None)
        return wf

    def _resolve_schedule(self, ident: str) -> Any:
        key = str(ident or "").strip()
        if not key:
            return None
        sch = db.get_schedule(key)
        if not sch:
            sch = next((s for s in db.list_schedules() if s.name == key), None)
        return sch

    def _tool_list_tables(self, _: dict[str, Any]) -> dict[str, Any]:
        pools = db.list_pools()
        items = []
        for p in pools[:30]:
            fields_out = []
            for f in (p.get("fields") or []):
                f_info: dict[str, Any] = {
                    "name": f["name"],
                    "field_key": f["field_key"],
                    "field_type": f["field_type"],
                }
                opts = (f.get("config") or {}).get("options") if isinstance(f.get("config"), dict) else None
                if isinstance(opts, list) and opts:
                    f_info["options"] = [
                        (o.get("label") or o.get("value")) if isinstance(o, dict) else str(o)
                        for o in opts[:20]
                    ]
                fields_out.append(f_info)
            items.append({
                "id": p["id"],
                "name": p["name"],
                "description": p.get("description", ""),
                "mode": p.get("mode", "consume_once"),
                "total_count": p.get("total_count", 0),
                "available_count": p.get("available_count", 0),
                "consumed_count": p.get("consumed_count", 0),
                "review_count": p.get("review_count", 0),
                "fields": fields_out,
                "views": [
                    {"id": v["id"], "name": v["name"], "view_type": v.get("view_type", "grid")}
                    for v in (p.get("views") or [])[:10]
                ],
            })
        return {"ok": True, "tables": items}

    def _tool_get_table_rows(self, args: dict[str, Any]) -> dict[str, Any]:
        target = str(args.get("table_name") or "").strip()
        if not target:
            return {"ok": False, "error": "table_name 不能为空"}
        limit = max(1, min(20, int(args.get("limit") or 5)))
        query = str(args.get("query") or "").strip()
        status = str(args.get("status") or "").strip()
        view_id = str(args.get("view_id") or "").strip()
        raw_page = args.get("page")
        if self.draft_mode and not query and not status and not view_id and raw_page is None:
            pool = db.get_pool(target, page=1)
        elif query or status or view_id or raw_page is not None:
            pool = db.get_pool(
                target,
                page=max(1, int(raw_page or 1)),
                query=query,
                status=status,
                view_id=view_id,
            )
        else:
            pool = db.get_pool(target)
        if not pool:
            return {"ok": False, "error": f"未找到多维表: {target}"}
        rows = [
            {"id": it["id"], "status": it["status"], "value": it["value"]}
            for it in (pool.get("items") or [])[:limit]
        ]
        return {
            "ok": True,
            "table": pool["name"],
            "rows": rows,
            "total": pool.get("total_count", 0),
            "available": pool.get("available_count", 0),
        }

    def _tool_find_table_rows(self, args: dict[str, Any]) -> dict[str, Any]:
        target = str(args.get("table_name") or "").strip()
        fkey = str(args.get("field_key") or "").strip()
        if not target or not fkey:
            return {"ok": False, "error": "table_name 与 field_key 必填"}
        op = str(args.get("op") or "eq").strip()
        if op not in ("eq", "neq", "contains", "not_contains", "gt", "lt", "is_empty", "not_empty"):
            op = "eq"
        val = args.get("value", "")
        status = str(args.get("status") or "").strip()
        limit = max(1, min(20, int(args.get("limit") or 10)))
        try:
            hits = db.find_pool_rows(target, field_ident=fkey, op=op, value=val, status=status, limit=limit)
        except KeyError as exc:
            return {"ok": False, "error": str(exc)}
        rows = [{"id": it["id"], "status": it["status"], "value": it["value"]} for it in hits]
        return {"ok": True, "table": target, "found": bool(rows), "count": len(rows), "rows": rows}

    def _tool_propose_table(self, args: dict[str, Any]) -> dict[str, Any]:
        try:
            draft = TableDraft.model_validate(args)
            if self.compiled_workflow:
                check_table_reference(draft, self.compiled_workflow["steps"])
        except ValidationError as exc:
            return {"ok": False, "error": "数据表草稿无效，请核对名称、字段和空表要求。" + exc.errors()[0]["msg"]}
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        self.table_draft = draft
        return {"ok": True, "table_draft": draft.model_dump(), "saved": False}

    def _tool_create_table(self, args: dict[str, Any]) -> dict[str, Any]:
        if not self.allow_mutations:
            return {"ok": False, "error": "当前只读预览模式不允许直接创建数据表"}
        name = str(args.get("name") or "").strip()[:64]
        if not name:
            return {"ok": False, "error": "表名不能为空"}
        existing = db.get_pool(name)
        if existing:
            return {
                "ok": True,
                "already_exists": True,
                "table": {
                    "id": existing["id"],
                    "name": existing["name"],
                    "mode": existing["mode"],
                    "fields": [f["field_key"] for f in (existing.get("fields") or [])],
                },
            }
        mode = str(args.get("mode") or "consume_once")
        if mode not in ("consume_once", "cycle", "random"):
            mode = "consume_once"
        raw_fields = args.get("fields") or []
        fields: list[DataFieldCreate] = []
        for f in raw_fields[:30]:
            if not isinstance(f, dict):
                continue
            fname = str(f.get("name") or f.get("field_key") or "").strip()
            fkey = str(f.get("field_key") or fname).strip()
            ftype_raw = str(f.get("field_type") or "text").strip()
            ftype: FieldType = ftype_raw if ftype_raw in VALID_FIELD_TYPES else "text"  # type: ignore[assignment]
            cfg: dict[str, Any] = {}
            raw_opts = f.get("options")
            if isinstance(raw_opts, list) and raw_opts and ftype in ("select", "multi_select"):
                palette = ("blue", "emerald", "amber", "violet", "rose", "slate")
                cfg["options"] = [
                    {"id": f"opt_{idx}", "label": str(o).strip(), "color": palette[idx % len(palette)]}
                    for idx, o in enumerate(raw_opts[:30]) if str(o).strip()
                ]
            if fname:
                fields.append(DataFieldCreate(name=fname, field_key=fkey, field_type=ftype, config=cfg))
        initial_rows = [r for r in (args.get("initial_rows") or []) if isinstance(r, dict)][:200]
        created = db.create_pool(
            DataPoolCreate(
                name=name,
                description=str(args.get("description") or "").strip()[:300],
                mode=mode,  # type: ignore[arg-type]
                fields=fields,
                initial_items=initial_rows,
            )
        )
        self._emit_pool_updated(created["id"])
        summary = {
            "id": created["id"],
            "name": created["name"],
            "mode": created["mode"],
            "row_count": created.get("total_count", len(initial_rows)),
            "fields": [f["field_key"] for f in (created.get("fields") or [])],
        }
        self.created_tables.append(summary)
        return {"ok": True, "table": summary}

    def _tool_add_table_rows(self, args: dict[str, Any]) -> dict[str, Any]:
        if not self.allow_mutations:
            return {"ok": False, "error": "当前只读模式不允许写入数据表"}
        target = str(args.get("table_name") or "").strip()
        rows = [r for r in (args.get("rows") or []) if isinstance(r, dict)][:200]
        if not target or not rows:
            return {"ok": False, "error": "table_name 和非空 rows 必填"}
        existing = db.get_pool(target, include_items=False)
        defined_keys = {f["field_key"] for f in ((existing or {}).get("fields") or [])}
        unknown_keys = sorted({str(k) for r in rows for k in r.keys()} - defined_keys) if defined_keys else []
        try:
            res = db.push_pool_items(target, rows, summary=True)
        except KeyError as exc:
            return {"ok": False, "error": str(exc)}
        self._emit_pool_updated(res["pool"]["id"])
        info = {"id": res["pool"]["id"], "name": res["pool"]["name"], "added": res["added"]}
        self.updated_tables.append(info)
        out: dict[str, Any] = {"ok": True, **info}
        if unknown_keys:
            out["unknown_keys_warning"] = (
                f"以下键名原本不在表字段中（已自动补充列）：{unknown_keys}；原定义字段为 {sorted(defined_keys)}"
            )
        return out

    def _tool_update_table_row(self, args: dict[str, Any]) -> dict[str, Any]:
        if not self.allow_mutations:
            return {"ok": False, "error": "当前只读模式不允许修改数据表行"}
        target = str(args.get("table_name") or "").strip()
        row_id = str(args.get("row_id") or "").strip()
        cells = args.get("cells") if isinstance(args.get("cells"), dict) else None
        status = str(args.get("status") or "").strip() or None
        if not target or not row_id:
            return {"ok": False, "error": "table_name 与 row_id 必填"}
        if cells is None and status is None:
            return {"ok": False, "error": "至少提供 cells 或 status 之一"}
        if status is not None and status not in ("available", "consumed"):
            return {"ok": False, "error": "status 仅支持 available 或 consumed"}
        try:
            updated = db.patch_pool_row(target, row_id, cells=cells, status=status)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        if not updated:
            return {"ok": False, "error": f"未找到行: {row_id}"}
        pool = db.get_pool(target, include_items=False)
        pid = pool["id"] if pool else ""
        pname = pool["name"] if pool else target
        self._emit_pool_updated(pid)
        self.updated_tables.append({"id": pid, "name": pname, "updated_row": row_id})
        return {"ok": True, "table": pname, "row": {"id": updated["id"], "status": updated["status"], "value": updated["value"]}}

    def _tool_update_table_schema(self, args: dict[str, Any]) -> dict[str, Any]:
        if not self.allow_mutations:
            return {"ok": False, "error": "当前只读模式不允许修改数据表结构"}
        target = str(args.get("table_name") or "").strip()
        action = str(args.get("action") or "").strip()
        if not target or action not in ("add_field", "update_meta", "create_view"):
            return {"ok": False, "error": "table_name 与有效 action(add_field/update_meta/create_view) 必填"}
        pool = db.get_pool(target, include_items=False)
        if not pool:
            return {"ok": False, "error": f"未找到多维表: {target}"}
        pid = pool["id"]
        try:
            if action == "add_field":
                fname = str(args.get("field_name") or args.get("field_key") or "").strip()
                fkey = str(args.get("field_key") or fname).strip()
                if not fname:
                    return {"ok": False, "error": "add_field 需要 field_name"}
                ftype_raw = str(args.get("field_type") or "text").strip()
                ftype: FieldType = ftype_raw if ftype_raw in VALID_FIELD_TYPES else "text"  # type: ignore[assignment]
                cfg: dict[str, Any] = {}
                if isinstance(args.get("options"), list) and args["options"] and ftype in ("select", "multi_select"):
                    palette = ("blue", "emerald", "amber", "violet", "rose", "slate")
                    cfg["options"] = [
                        {"id": f"opt_{idx}", "label": str(o).strip(), "color": palette[idx % len(palette)]}
                        for idx, o in enumerate(args["options"][:30]) if str(o).strip()
                    ]
                field = db.create_pool_field(pid, DataFieldCreate(name=fname, field_key=fkey, field_type=ftype, config=cfg))
                self._emit_pool_updated(pid)
                self.updated_tables.append({"id": pid, "name": pool["name"], "added_field": field["field_key"]})
                return {"ok": True, "table": pool["name"], "field": {"id": field["id"], "name": field["name"], "field_key": field["field_key"], "field_type": field["field_type"]}}
            if action == "update_meta":
                patch_kw: dict[str, Any] = {}
                if args.get("new_name"):
                    patch_kw["name"] = str(args["new_name"]).strip()[:64]
                if args.get("description") is not None:
                    patch_kw["description"] = str(args["description"]).strip()[:300]
                if args.get("mode") in ("consume_once", "cycle", "random"):
                    patch_kw["mode"] = args["mode"]
                if not patch_kw:
                    return {"ok": False, "error": "update_meta 需要 new_name / description / mode 至少一项"}
                updated = db.update_pool(pid, DataPoolUpdate(**patch_kw), summary=True)
                self._emit_pool_updated(pid)
                self.updated_tables.append({"id": pid, "name": (updated or pool)["name"], "updated_meta": True})
                return {"ok": True, "table": {"id": pid, "name": (updated or pool)["name"], "mode": (updated or pool)["mode"]}}
            # create_view
            vname = str(args.get("view_name") or "").strip()[:48]
            if not vname:
                return {"ok": False, "error": "create_view 需要 view_name"}
            vtype = "kanban" if str(args.get("view_type") or "grid") == "kanban" else "grid"
            filters = [
                ViewFilterRule(
                    field=str(f.get("field") or "").strip(),
                    op=f.get("op") if f.get("op") in ("eq", "neq", "contains", "not_contains", "gt", "lt", "is_empty", "not_empty") else "eq",
                    value=f.get("value", ""),
                )
                for f in (args.get("filters") or [])
                if isinstance(f, dict) and str(f.get("field") or "").strip()
            ]
            sorts = [
                ViewSortRule(
                    field=str(s.get("field") or "").strip(),
                    direction="desc" if str(s.get("direction") or "asc").lower() == "desc" else "asc",
                )
                for s in (args.get("sorts") or [])
                if isinstance(s, dict) and str(s.get("field") or "").strip()
            ]
            view = db.create_pool_view(pid, DataViewCreate(name=vname, view_type=vtype, filters=filters, sorts=sorts))
            self._emit_pool_updated(pid)
            self.updated_tables.append({"id": pid, "name": pool["name"], "created_view": view["name"]})
            return {"ok": True, "table": pool["name"], "view": {"id": view["id"], "name": view["name"], "view_type": view.get("view_type", "grid")}}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def _tool_manage_table_rows(self, args: dict[str, Any]) -> dict[str, Any]:
        if not self.allow_mutations:
            return {"ok": False, "error": "当前只读模式不允许批量维护数据表行"}
        target = str(args.get("table_name") or "").strip()
        action = str(args.get("action") or "").strip()
        if not target or action not in ("reset_all", "clear_consumed", "delete_rows"):
            return {"ok": False, "error": "table_name 与有效 action(reset_all/clear_consumed/delete_rows) 必填"}
        pool = db.get_pool(target, include_items=False)
        if not pool:
            return {"ok": False, "error": f"未找到多维表: {target}"}
        pid = pool["id"]
        try:
            if action == "reset_all":
                res = db.reset_pool_items(pid, summary=True)
                self._emit_pool_updated(pid)
                self.updated_tables.append({"id": pid, "name": pool["name"], "action": "reset_all"})
                return {"ok": True, "table": pool["name"], "action": "reset_all", "available_count": res.get("available_count", 0)}
            if action == "clear_consumed":
                res = db.clear_consumed_items(pid, summary=True)
                self._emit_pool_updated(pid)
                self.updated_tables.append({"id": pid, "name": pool["name"], "action": "clear_consumed"})
                return {"ok": True, "table": pool["name"], "action": "clear_consumed", "total_count": res.get("total_count", 0)}
            row_ids = [str(rid).strip() for rid in (args.get("row_ids") or []) if str(rid).strip()]
            if not row_ids:
                return {"ok": False, "error": "delete_rows 需要非空 row_ids 列表"}
            db.delete_pool_items(pid, row_ids)
            self._emit_pool_updated(pid)
            self.updated_tables.append({"id": pid, "name": pool["name"], "deleted": len(row_ids)})
            return {"ok": True, "table": pool["name"], "action": "delete_rows", "deleted_count": len(row_ids)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def _tool_link_tables(self, args: dict[str, Any]) -> dict[str, Any]:
        if not self.allow_mutations:
            return {"ok": False, "error": "当前只读模式不允许修改表结构"}
        src = str(args.get("src_table") or "").strip()
        dst = str(args.get("target_table") or "").strip()
        fname = str(args.get("field_name") or "").strip()
        fkey = str(args.get("field_key") or fname).strip()
        if not src or not dst or not fname:
            return {"ok": False, "error": "src_table、field_name、target_table 均必填"}
        target_pool = db.get_pool(dst, include_items=False)
        if not target_pool:
            return {"ok": False, "error": f"目标多维表不存在: {dst}"}
        try:
            field = db.create_pool_field(
                src,
                DataFieldCreate(
                    name=fname,
                    field_key=fkey,
                    field_type="link",
                    config={
                        "target_pool_id": target_pool["id"],
                        "allow_multiple": bool(args.get("allow_multiple", False)),
                    },
                    create_reverse=True,
                ),
            )
            self._emit_pool_updated()
            return {"ok": True, "field": {"id": field["id"], "name": field["name"], "field_key": field["field_key"]}}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def _tool_list_workflows(self, _: dict[str, Any]) -> dict[str, Any]:
        if self.draft_mode:
            return {"ok": True, "workflows": db.mobile_workflows()[:30]}
        wfs = db.list_workflows()
        return {
            "ok": True,
            "workflows": [
                {
                    "id": w.id,
                    "name": w.name,
                    "description": w.description,
                    "category": w.category,
                    "step_count": len(w.steps or []),
                    "variables": list((w.variables or {}).keys())[:10],
                    "inputs": [i.key for i in (w.inputs or [])][:10],
                }
                for w in wfs[:30]
            ],
        }

    def _tool_get_workflow_detail(self, args: dict[str, Any]) -> dict[str, Any]:
        ident = str(args.get("workflow_id_or_name") or "").strip()
        if not ident:
            return {"ok": False, "error": "workflow_id_or_name 不能为空"}
        wf = self._resolve_workflow(ident)
        if not wf:
            return {"ok": False, "error": f"未找到工作流: {ident}"}
        code = (wf.script_code or "").strip() or steps_to_python(wf.steps or [])
        wf_info: dict[str, Any] = {
            "id": wf.id,
            "name": wf.name,
            "description": wf.description,
            "step_count": len(wf.steps or []),
            "variables": wf.variables or {},
            "inputs": [i.model_dump() for i in (wf.inputs or [])],
            "outputs": [o.model_dump() for o in (wf.outputs or [])],
            "step_index": _flatten_step_index(wf.steps or []),
            "python_code": code[:12000],
        }
        if not self.draft_mode:
            try:
                diag = static_diagnose_workflow(wf, workflow_id=wf.id, db_override=db)
                wf_info["diagnosis"] = {
                    "score": diag["score"],
                    "lane": diag["concurrency_lane"],
                    "summary": diag["summary"],
                    "issues": diag["issues"][:10],
                }
            except Exception:
                pass
        return {"ok": True, "workflow": wf_info}

    def _tool_list_schedules(self, _: dict[str, Any]) -> dict[str, Any]:
        items = db.list_schedules()
        return {
            "ok": True,
            "schedules": [
                {
                    "id": s.id,
                    "name": s.name,
                    "workflow_id": s.workflow_id,
                    "workflow_name": s.workflow_name,
                    "trigger_type": s.trigger_type,
                    "cron_expr": s.cron_expr,
                    "interval_seconds": s.interval_seconds,
                    "run_at": s.run_at,
                    "enabled": s.enabled,
                    "prevent_overlap": s.prevent_overlap,
                    "max_retries": s.max_retries,
                    "timezone": s.timezone,
                    "catch_up_missed": s.catch_up_missed,
                    "variables": s.variables or {},
                    "next_run_at": schedule_manager.get_next_run_time(s.id) or s.next_run_at,
                    "last_run_at": s.last_run_at,
                }
                for s in items[:30]
            ],
        }

    def _validate_and_compile_python(
        self, code: str, existing_steps: list[WorkflowStep] | None = None,
    ) -> tuple[list[WorkflowStep], int]:
        ok, steps, err, lineno = python_to_steps(code, existing_steps or [])
        if not ok:
            raise ValueError(f"脚本第 {lineno or '?'} 行语法错误: {err}")
        return steps, validate_step_count(steps)

    def _tool_create_subworkflow(self, args: dict[str, Any]) -> dict[str, Any]:
        if not self.allow_mutations:
            return {"ok": False, "error": "当前只读模式不允许创建子流程"}
        name = str(args.get("name") or "AI 子流程").strip()[:48] or "AI 子流程"
        description = str(args.get("description") or "").strip()[:300]
        code = str(args.get("python_code") or "").strip()
        if not code:
            return {"ok": False, "error": "python_code 不能为空"}
        try:
            steps, total_steps = self._validate_and_compile_python(code)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}

        inputs = [
            WorkflowInput(
                key=str(item.get("key") or "").strip(),
                type=item.get("type") if item.get("type") in ("string", "number", "boolean", "json", "any") else "string",
                required=bool(item.get("required", False)),
                desc=str(item.get("desc") or ""),
            )
            for item in (args.get("inputs") or [])
            if isinstance(item, dict) and str(item.get("key") or "").strip()
        ]
        outputs = [
            WorkflowOutput(
                key=str(item.get("key") or "").strip(),
                desc=str(item.get("desc") or ""),
            )
            for item in (args.get("outputs") or [])
            if isinstance(item, dict) and str(item.get("key") or "").strip()
        ]

        created = db.create_workflow(
            WorkflowCreate(
                name=name,
                description=description,
                category="子流程",
                mode="steps",
                steps=steps,
                script_code=steps_to_python(steps),
                inputs=inputs,
                outputs=outputs,
            )
        )
        info = {
            "id": created.id,
            "name": created.name,
            "step_count": total_steps,
            "inputs": [i.key for i in inputs],
            "outputs": [o.key for o in outputs],
        }
        self.created_workflows.append(info)
        return {"ok": True, "workflow_id": created.id, **info}

    def _tool_compile_workflow_script(self, args: dict[str, Any]) -> dict[str, Any]:
        name = str(args.get("name") or "AI 生成工作流").strip()[:48] or "AI 生成工作流"
        description = str(args.get("description") or "").strip()[:300]
        code = str(args.get("python_code") or "").strip()
        if not code:
            return {"ok": False, "error": "python_code 不能为空"}

        raw_mode = str(args.get("apply_mode") or "auto").strip()
        if raw_mode not in ("auto", "replace_current", "append_current", "create_new"):
            raw_mode = "auto"
        if raw_mode == "auto":
            apply_mode = "replace_current" if self.has_bound_workflow else "create_new"
        elif not self.has_bound_workflow and raw_mode in ("replace_current", "append_current"):
            apply_mode = "create_new"
        else:
            apply_mode = raw_mode

        if apply_mode == "replace_current" and not self.allow_replace:
            return {"ok": False, "error": "当前脚本上下文不完整，请改用 append_current 追加或创建独立草稿"}

        existing_wf = (
            db.get_workflow(self.existing_workflow_id)
            if (apply_mode == "replace_current" and self.existing_workflow_id and not self.draft_mode)
            else None
        )
        existing_steps = list(existing_wf.steps) if existing_wf and existing_wf.steps else []
        try:
            steps, total_steps = self._validate_and_compile_python(code, existing_steps=existing_steps)
            if self.draft_mode:
                WorkflowDraft(name=name, description=description, steps=steps).to_create()
            if self.table_draft:
                check_table_reference(self.table_draft, steps)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}

        variables, inputs, outputs, settings_dict = _parse_workflow_io_and_settings(
            args,
            base_variables=(existing_wf.variables if existing_wf else None),
            base_settings=(existing_wf.settings if existing_wf else None),
        )
        audit_errors, audit_warnings = audit_compiled_workflow_steps(
            steps,
            self.user_prompt,
            variables=variables,
            inputs=inputs,
            workflow_id=self.existing_workflow_id,
            is_append=(apply_mode == "append_current"),
            db_override=db,
            skip_db_scan=self.draft_mode,
        )
        if audit_errors:
            return {"ok": False, "error": "；".join(audit_errors)}

        compiled: dict[str, Any] = {
            "name": name,
            "description": description,
            "steps": steps,
            "script_code": steps_to_python(steps) if existing_steps else code,
            "apply_mode": apply_mode,
        }
        if variables is not None:
            compiled["variables"] = variables
        if inputs is not None:
            compiled["inputs"] = [i.model_dump() for i in inputs]
        if outputs is not None:
            compiled["outputs"] = [o.model_dump() for o in outputs]
        if settings_dict is not None:
            compiled["settings"] = settings_dict
        self.compiled_workflow = compiled

        result: dict[str, Any] = {
            "ok": True,
            "name": name,
            "apply_mode": apply_mode,
            "top_level_steps": len(steps),
            "total_steps": total_steps,
            "step_types": [s.type for s in steps],
            "steps_outline": _flatten_step_index(steps, max_items=40),
        }
        if audit_warnings:
            result["architecture_warnings"] = audit_warnings
        return result

    def _tool_patch_workflow_steps(self, args: dict[str, Any]) -> dict[str, Any]:
        if not self.allow_mutations:
            return {"ok": False, "error": "当前只读模式不允许修补流程步骤"}
        ops = args.get("operations")
        if not isinstance(ops, list) or not ops:
            return {"ok": False, "error": "operations 必须是非空数组"}

        target_ident = str(args.get("workflow_id") or "").strip()
        wf = None
        base_steps: list[WorkflowStep] = []
        base_name = ""
        base_desc = ""
        base_vars: dict[str, Any] = {}
        base_inputs: list[WorkflowInput] = []
        base_outputs: list[WorkflowOutput] = []
        base_settings = WorkflowSettings()

        if not target_ident and self.compiled_workflow is not None:
            cw = self.compiled_workflow
            base_steps = list(cw["steps"])
            base_name = str(cw.get("name") or "")
            base_desc = str(cw.get("description") or "")
            base_vars = dict(cw.get("variables") or {})
            base_inputs = [WorkflowInput(**i) for i in (cw.get("inputs") or []) if isinstance(i, dict)]
            base_outputs = [WorkflowOutput(**o) for o in (cw.get("outputs") or []) if isinstance(o, dict)]
            if isinstance(cw.get("settings"), dict):
                base_settings = WorkflowSettings(**cw["settings"])
        else:
            lookup = target_ident or self.existing_workflow_id
            wf = self._resolve_workflow(lookup)
            if not wf:
                return {"ok": False, "error": f"未找到可修补的工作流: {lookup or '当前绑定流程'}"}
            base_steps = list(wf.steps or [])
            base_name = wf.name
            base_desc = wf.description
            base_vars = dict(wf.variables or {})
            base_inputs = list(wf.inputs or [])
            base_outputs = list(wf.outputs or [])
            base_settings = wf.settings or WorkflowSettings()

        try:
            patched_steps, applied = _apply_step_patch_ops(base_steps, ops)
            total_steps = validate_step_count(patched_steps)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}

        name = str(args.get("name") or base_name or "AI 修补工作流").strip()[:48]
        description = str(args.get("description") if args.get("description") is not None else base_desc).strip()[:300]
        variables, inputs, outputs, settings_dict = _parse_workflow_io_and_settings(
            args, base_variables=base_vars, base_settings=base_settings,
        )
        eff_vars = variables if variables is not None else base_vars
        eff_inputs = inputs if inputs is not None else base_inputs
        eff_outputs = outputs if outputs is not None else base_outputs
        eff_wf_id = wf.id if wf else self.existing_workflow_id

        audit_errors, audit_warnings = audit_compiled_workflow_steps(
            patched_steps,
            self.user_prompt,
            variables=eff_vars,
            inputs=eff_inputs,
            workflow_id=eff_wf_id,
            is_append=False,
            db_override=db,
            skip_db_scan=False,
        )
        if audit_errors:
            return {"ok": False, "error": "；".join(audit_errors)}

        apply_mode = "replace_current" if self.has_bound_workflow else "create_new"
        compiled: dict[str, Any] = {
            "name": name,
            "description": description,
            "steps": patched_steps,
            "script_code": steps_to_python(patched_steps),
            "apply_mode": apply_mode,
        }
        if eff_vars:
            compiled["variables"] = eff_vars
        if eff_inputs:
            compiled["inputs"] = [i.model_dump() for i in eff_inputs]
        if eff_outputs:
            compiled["outputs"] = [o.model_dump() for o in eff_outputs]
        if settings_dict is not None:
            compiled["settings"] = settings_dict
        self.compiled_workflow = compiled

        result: dict[str, Any] = {
            "ok": True,
            "name": name,
            "apply_mode": apply_mode,
            "applied_ops": applied,
            "top_level_steps": len(patched_steps),
            "total_steps": total_steps,
            "steps_outline": _flatten_step_index(patched_steps, max_items=40),
        }
        if audit_warnings:
            result["architecture_warnings"] = audit_warnings
        return result

    def _tool_plan_schedule(self, args: dict[str, Any]) -> dict[str, Any]:
        name = str(args.get("name") or "定时自动执行").strip()[:60]
        trigger_type = str(args.get("trigger_type") or "cron").strip()
        if trigger_type not in ("cron", "interval", "once"):
            return {"ok": False, "error": "trigger_type 仅支持 cron / interval / once"}
        cron_expr = str(args.get("cron_expr") or "").strip() or None
        interval_seconds = args.get("interval_seconds")
        run_at = str(args.get("run_at") or "").strip() or None
        enabled = bool(args.get("enabled", False))
        raw_wf_ref = str(args.get("workflow_id") or "").strip()
        create_now = bool(args.get("create_now", False))
        variables = args.get("variables") if isinstance(args.get("variables"), dict) else {}
        prevent_overlap = bool(args.get("prevent_overlap", True))
        max_retries = max(0, min(5, int(args.get("max_retries") or 0)))
        timezone = str(args.get("timezone") or "").strip()
        catch_up_missed = bool(args.get("catch_up_missed", False))

        resolved_wf = self._resolve_workflow(raw_wf_ref) if raw_wf_ref else None
        if resolved_wf is None and create_now and not raw_wf_ref and self.existing_workflow_id:
            resolved_wf = db.get_workflow(self.existing_workflow_id)
        workflow_id = resolved_wf.id if resolved_wf else raw_wf_ref

        probe = ScheduleCreate(
            workflow_id=workflow_id or "__pending__",
            name=name,
            enabled=enabled,
            trigger_type=trigger_type,  # type: ignore[arg-type]
            cron_expr=cron_expr,
            interval_seconds=int(interval_seconds) if interval_seconds is not None else None,
            run_at=run_at,
            variables=variables,
            prevent_overlap=prevent_overlap,
            max_retries=max_retries,
            timezone=timezone,
            catch_up_missed=catch_up_missed,
        )
        try:
            validate_schedule(probe)
        except Exception as exc:
            return {"ok": False, "error": f"定时规则无效: {exc}"}

        next_times: list[str] = []
        if trigger_type == "cron" and cron_expr:
            try:
                next_times = preview_cron_times(cron_expr, 3, timezone)
            except Exception:
                next_times = []

        spec = {
            "name": name,
            "trigger_type": trigger_type,
            "cron_expr": cron_expr,
            "interval_seconds": probe.interval_seconds,
            "run_at": run_at,
            "enabled": enabled,
            "workflow_id": workflow_id,
            "variables": variables,
            "prevent_overlap": prevent_overlap,
            "max_retries": max_retries,
            "timezone": timezone,
            "catch_up_missed": catch_up_missed,
        }
        if create_now and self.allow_mutations and workflow_id and resolved_wf is not None:
            created = db.create_schedule(probe)
            schedule_manager.sync_schedule(created)
            created.next_run_at = schedule_manager.get_next_run_time(created.id)
            item = created.model_dump()
            self.created_schedules.append(item)
            return {"ok": True, "created": True, "schedule": item, "next_run_times": next_times}

        self.planned_schedules.append(spec)
        return {"ok": True, "created": False, "schedule": spec, "next_run_times": next_times}

    def _tool_update_schedule(self, args: dict[str, Any]) -> dict[str, Any]:
        if not self.allow_mutations:
            return {"ok": False, "error": "当前只读模式不允许修改定时任务"}
        ident = str(args.get("schedule_id_or_name") or "").strip()
        if not ident:
            return {"ok": False, "error": "schedule_id_or_name 不能为空"}
        existing = self._resolve_schedule(ident)
        if not existing:
            return {"ok": False, "error": f"未找到定时任务: {ident}"}
        patch_data: dict[str, Any] = {}
        for key in ("name", "enabled", "trigger_type", "cron_expr", "interval_seconds", "run_at", "variables", "prevent_overlap", "max_retries", "timezone", "catch_up_missed"):
            if key in args and args[key] is not None:
                patch_data[key] = args[key]
        if not patch_data:
            return {"ok": False, "error": "未提供任何要修改的字段"}
        merged = existing.model_dump()
        merged.update(patch_data)
        try:
            validate_schedule(ScheduleCreate(**{k: merged[k] for k in ScheduleCreate.model_fields if k in merged}))
            updated = db.update_schedule(existing.id, ScheduleUpdate(**patch_data))
        except Exception as exc:
            return {"ok": False, "error": f"修改定时任务失败: {exc}"}
        if not updated:
            return {"ok": False, "error": f"更新定时任务失败: {existing.id}"}
        schedule_manager.sync_schedule(updated)
        updated.next_run_at = schedule_manager.get_next_run_time(updated.id)
        item = updated.model_dump()
        self.updated_schedules.append(item)
        return {"ok": True, "schedule": item}

    def _tool_delete_schedule(self, args: dict[str, Any]) -> dict[str, Any]:
        if not self.allow_mutations:
            return {"ok": False, "error": "当前只读模式不允许删除定时任务"}
        ident = str(args.get("schedule_id_or_name") or "").strip()
        if not ident:
            return {"ok": False, "error": "schedule_id_or_name 不能为空"}
        existing = self._resolve_schedule(ident)
        if not existing:
            return {"ok": False, "error": f"未找到定时任务: {ident}"}
        deleted = db.delete_schedule(existing.id)
        schedule_manager.sync_schedule(None, schedule_id=existing.id)
        self.updated_schedules.append({"id": existing.id, "name": existing.name, "deleted": True})
        return {"ok": deleted, "deleted_id": existing.id, "name": existing.name}

    def _tool_preview_cron(self, args: dict[str, Any]) -> dict[str, Any]:
        expr = str(args.get("cron_expr") or "").strip()
        if not expr:
            return {"ok": False, "error": "cron_expr 不能为空"}
        count = max(1, min(10, int(args.get("count") or 5)))
        try:
            times = preview_cron_times(expr, count)
            return {"ok": True, "cron_expr": expr, "next_run_times": times}
        except Exception as exc:
            return {"ok": False, "error": f"Cron 表达式无效: {exc}"}

    def _tool_get_schedule_occurrences(self, args: dict[str, Any]) -> dict[str, Any]:
        ident = str(args.get("schedule_id_or_name") or "").strip()
        if not ident:
            return {"ok": False, "error": "schedule_id_or_name 不能为空"}
        existing = self._resolve_schedule(ident)
        if not existing:
            return {"ok": False, "error": f"未找到定时任务: {ident}"}
        limit = max(1, min(20, int(args.get("limit") or 10)))
        occs = db.list_schedule_occurrences(existing.id, limit=limit)
        return {"ok": True, "schedule_id": existing.id, "schedule_name": existing.name, "occurrences": occs}

    def _tool_start_recording(self, args: dict[str, Any]) -> dict[str, Any]:
        if not self.allow_mutations:
            return {"ok": False, "error": "当前只读模式不允许启动录制"}
        from app.core.overlay_tools import toolbox_manager
        from app.core.recorder import recorder
        from app.core.window_engine import list_windows

        if len(list_windows()) == 0:
            return {"ok": False, "error": "当前后端运行在非交互桌面会话中，无法捕获本机键鼠录制"}
        if recorder.is_recording:
            return {"ok": True, "already_recording": True, "message": "录制器已在运行中，请直接操作后按 ESC 结束"}
        target_wf = str(args.get("target_workflow_id") or "").strip() or None
        st = recorder.start(target_workflow_id=target_wf, ignore_studio=True)
        toolbox_manager.open_recorder_pill()
        return {"ok": True, "recording": True, "status": st}

    def _tool_stop_recording(self, _: dict[str, Any]) -> dict[str, Any]:
        if not self.allow_mutations:
            return {"ok": False, "error": "当前只读模式不允许停止录制"}
        from app.core.overlay_tools import toolbox_manager
        from app.core.recorder import recorder

        if not recorder.is_recording:
            return {"ok": False, "error": "当前没有正在进行的录制"}
        res = recorder.stop()
        toolbox_manager.close_recorder_pill()
        raw_steps = [WorkflowStep(**s) for s in (res.get("steps") or [])]
        return {
            "ok": True,
            "step_count": len(raw_steps),
            "python_code": steps_to_python(raw_steps)[:6000] if raw_steps else "",
            "target_workflow_id": res.get("target_workflow_id") or "",
        }

    def _tool_run_workflow_dry_run(self, args: dict[str, Any]) -> dict[str, Any]:
        wf_id = str(args.get("workflow_id") or "").strip()
        self.preview = {
            "ok": False, "mode": "static_preview", "executed": False, "run_id": None,
            "summary": "静态预演未完成，未运行流程。",
        }
        try:
            cap = int(args.get("max_items") or 1)
        except (TypeError, ValueError, OverflowError):
            self.preview["error"] = "max_items 应为整数"
            return self.preview
        wf = db.get_workflow(wf_id) if wf_id else None
        if not wf:
            self.preview["error"] = "请提供已保存的工作流 ID"
            return self.preview
        self.preview = preview_workflow(wf, cap)
        return {**self.preview, "_terminate_loop": True}

    def _tool_get_run_report(self, args: dict[str, Any]) -> dict[str, Any]:
        run_id = str(args.get("run_id") or "").strip()
        if not run_id:
            return {"ok": False, "error": "run_id 不能为空"}
        run = db.get_run(run_id)
        if not run:
            return {"ok": False, "error": f"运行记录不存在: {run_id}"}
        metrics = db.get_run_step_metrics(run_id)
        recent_logs = [
            {"level": l["level"], "step": l.get("step_name") or "", "msg": l["message"][:200]}
            for l in (run.get("logs") or [])[-20:]
        ]
        return {
            "ok": True,
            "run_id": run_id,
            "status": run.get("status"),
            "duration_ms": run.get("duration_ms"),
            "completed_steps": run.get("completed_steps"),
            "total_steps": run.get("total_steps"),
            "error_message": run.get("error_message") or "",
            "screenshot_path": run.get("screenshot_path") or "",
            "step_metrics": metrics[:30],
            "recent_logs": recent_logs,
        }

    def _tool_analyze_workflow_metrics(self, args: dict[str, Any]) -> dict[str, Any]:
        wf_id = str(args.get("workflow_id") or "").strip()
        if not wf_id:
            return {"ok": False, "error": "workflow_id 不能为空"}
        if not db.workflow_exists(wf_id):
            return {"ok": False, "error": f"工作流不存在: {wf_id}"}
        return {"ok": True, **db.get_workflow_metrics_summary(wf_id)}

    def _synthesize_persist_suggestion(
        self,
        *,
        goal: str,
        scope: str,
        url: str,
        window_title: str,
        suggest_name: str,
        res: dict[str, Any],
        trace_entry: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        if not res.get("success"):
            return None
        steps_used = int(res.get("steps_used") or 0)
        raw_trace = [a for a in (res.get("action_trace") or []) if isinstance(a, dict)]
        compiled = (
            {
                "script_code": str(trace_entry.get("distilled_python") or ""),
                "deterministic_steps": int(trace_entry.get("deterministic_steps") or 0),
                "inputs": list(trace_entry.get("inputs") or []),
                "variables": dict(trace_entry.get("variables") or {}),
                "summary_steps": list(trace_entry.get("summary_steps") or []),
                "zero_ai": bool(trace_entry.get("zero_ai", False)),
            }
            if trace_entry
            else distill_execution_trace(
                raw_trace,
                url=url,
                scope=scope,
                window_title=window_title,
                parameterize=True,
            )
        )
        det_count = int(compiled["deterministic_steps"] or 0)
        if det_count < 1 and steps_used < 2:
            return None
        zero_ai = bool(compiled["script_code"] and det_count >= 1)
        if zero_ai:
            code = str(compiled["script_code"])
            desc_prefix = f"已自动转为 {det_count} 步确定性任务（后续 0 费用复跑）"
        else:
            lines: list[str] = []
            eff_scope = "web" if url or scope == "web" else ("desktop" if scope == "desktop" else "auto")
            if url:
                lines.append("ctx.web.connect(mode='cdp', cdp_url='http://127.0.0.1:9222', channel='chrome', headless=False)")
                lines.append(f"ctx.web.goto({url!r}, wait_until='domcontentloaded')")
                lines.append(f"ctx.vars['res'] = ctx.ai.agent({goal!r}, scope='web', max_steps=12, allow_human_fallback=True)")
            else:
                wt_arg = f", window_title={window_title!r}" if window_title else ""
                lines.append(f"ctx.vars['res'] = ctx.ai.agent({goal!r}, scope={eff_scope!r}{wt_arg}, max_steps=12, allow_human_fallback=True)")
            code = "\n".join(lines)
            desc_prefix = f"由刚才操作沉淀（实跑 {steps_used} 步）"
        try:
            steps, _ = self._validate_and_compile_python(code)
        except ValueError:
            return None
        name = (suggest_name or goal).strip()[:32] or "对话沉淀任务"
        return {
            "name": name,
            "description": f"{desc_prefix}：{goal[:120]}",
            "apply_mode": "create_new",
            "steps": [s.model_dump() for s in steps],
            "script_code": code,
            "trace_id": str(trace_entry["id"]) if trace_entry and trace_entry.get("id") else "",
            "deterministic_steps": det_count,
            "zero_ai": zero_ai,
            "inputs": compiled["inputs"],
            "variables": compiled["variables"],
            "summary_steps": compiled["summary_steps"],
        }

    def _tool_execute_now(self, args: dict[str, Any]) -> dict[str, Any]:
        if not self.allow_mutations:
            return {"ok": False, "error": "当前只读模式不允许立即执行桌面或网页操作"}
        goal = str(args.get("goal") or "").strip()
        if not goal:
            return {"ok": False, "error": "goal 不能为空"}
        url = str(args.get("url") or "").strip()
        if url:
            try:
                parsed = urlsplit(url)
                if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None:
                    raise ValueError
            except ValueError:
                return {"ok": False, "error": "仅支持不带登录信息的 HTTP/HTTPS 网址"}
        scope = str(args.get("scope") or "auto").strip().lower()
        if scope not in ("auto", "web", "desktop"):
            scope = "auto"
        window_title = str(args.get("window_title") or "").strip()
        max_steps = max(1, min(20, int(args.get("max_steps") or 10)))
        silent_desktop = bool(args.get("silent_desktop", True))
        vision_mode = str(args.get("vision_mode") or "structure_first").strip().lower()
        if vision_mode not in ("structure_first", "always"):
            vision_mode = "structure_first"
        suggest_name = str(args.get("suggest_name") or "").strip()

        def _on_action(act: dict[str, Any]) -> None:
            if self.stream is not None:
                try:
                    self.stream.emit("tool", name=f"execute_now:{act.get('tool', 'step')}")
                except Exception:
                    pass

        try:
            res = runner.run_ephemeral_agent(
                goal=goal,
                scope=scope,
                url=url,
                window_title=window_title,
                max_steps=max_steps,
                vision_mode=vision_mode,
                silent_desktop=silent_desktop,
                stream=self.stream,
                on_action=_on_action,
                ai_bridge=self.agent_bridge,
            )
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

        self.execution_result = {
            "success": bool(res.get("success")),
            "summary": str(res.get("summary") or ""),
            "steps_used": int(res.get("steps_used") or 0),
            "tokens_used": int(res.get("tokens_used") or 0),
            "cache_hit": bool(res.get("cache_hit", False)),
            "needs_review": bool(res.get("needs_review", False)),
            "structure_only_steps": int(res.get("structure_only_steps") or 0),
            "vision_frames_used": int(res.get("vision_frames_used") or 0),
            "timings": res.get("timings") or {},
            "action_trace": res.get("action_trace") or [],
            "data": res.get("data") or {},
        }
        trace_entry = record_execution_trace(
            goal=goal, scope=scope, url=url, window_title=window_title, res=res,
        )
        if self.persist_suggestion is None:
            self.persist_suggestion = self._synthesize_persist_suggestion(
                goal=goal,
                scope=scope,
                url=url,
                window_title=window_title,
                suggest_name=suggest_name,
                res=res,
                trace_entry=trace_entry,
            )
        return {
            "ok": bool(res.get("success")),
            **self.execution_result,
            "trace_id": trace_entry["id"],
            "deterministic_distilled_steps": trace_entry["deterministic_steps"],
            "zero_ai": trace_entry["zero_ai"],
            "inputs": trace_entry["inputs"],
            "summary_steps": trace_entry["summary_steps"],
            "has_persist_suggestion": self.persist_suggestion is not None,
        }

    def _tool_inspect_live_page(self, args: dict[str, Any]) -> dict[str, Any]:
        cdp_url = str(args.get("cdp_url") or "http://127.0.0.1:9222").strip() or "http://127.0.0.1:9222"
        tab_index = int(args["tab_index"]) if args.get("tab_index") is not None else None
        tab_match = str(args.get("tab_match") or "").strip()
        search_text = str(args.get("search_text") or "").strip()
        max_controls = max(10, min(120, int(args.get("max_controls") or 72)))
        return inspect_live_browser_page(
            cdp_url=cdp_url,
            tab_index=tab_index,
            tab_match=tab_match,
            search_text=search_text,
            max_controls=max_controls,
        )

    def _tool_verify_web_selector(self, args: dict[str, Any]) -> dict[str, Any]:
        selector = str(args.get("selector") or "").strip()
        if not selector:
            return {"ok": False, "error": "selector 不能为空"}
        cdp_url = str(args.get("cdp_url") or "http://127.0.0.1:9222").strip() or "http://127.0.0.1:9222"
        tab_index = int(args["tab_index"]) if args.get("tab_index") is not None else None
        tab_match = str(args.get("tab_match") or "").strip()
        cands = [str(c) for c in (args.get("selector_candidates") or []) if str(c or "").strip()]
        return verify_web_selector_over_cdp(
            selector,
            cdp_url=cdp_url,
            tab_index=tab_index,
            tab_match=tab_match,
            selector_candidates=cands,
        )

    def _tool_check_browser_status(self, args: dict[str, Any]) -> dict[str, Any]:
        from app.core.web_engine import check_cdp_status, resolve_available_browser
        cdp_url = str(args.get("cdp_url") or "http://127.0.0.1:9222").strip() or "http://127.0.0.1:9222"
        status = check_cdp_status(cdp_url)
        ch, exe = resolve_available_browser("chrome")
        return {"ok": True, **status, "detected_channel": ch, "browser_found": bool(exe)}

    def _tool_launch_browser_cdp(self, args: dict[str, Any]) -> dict[str, Any]:
        if not self.allow_mutations:
            return {"ok": False, "error": "当前只读模式不允许启动浏览器"}
        from app.core.web_engine import launch_browser_with_cdp
        start_url = str(args.get("start_url") or "").strip()
        if start_url:
            try:
                parsed = urlsplit(start_url)
                if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None:
                    raise ValueError
            except ValueError:
                return {"ok": False, "error": "start_url 仅支持不带凭据的 HTTP/HTTPS 网址"}
        channel = "msedge" if str(args.get("channel") or "chrome").strip().lower() == "msedge" else "chrome"
        cdp_url = str(args.get("cdp_url") or "http://127.0.0.1:9222").strip() or "http://127.0.0.1:9222"
        try:
            res = launch_browser_with_cdp(cdp_url=cdp_url, channel=channel, start_url=start_url)
            return {"ok": bool(res.get("ok", True)), **res}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def _tool_list_desktop_windows(self, _: dict[str, Any]) -> dict[str, Any]:
        from app.core.sensory_motor import _is_own_ui_title
        from app.core.window_engine import list_windows
        try:
            wins = list_windows(include_empty_title=False)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        visible = [
            {
                "hwnd": w.get("hwnd"),
                "title": str(w.get("title") or "")[:120],
                "process": str(w.get("process") or ""),
                "foreground": bool(w.get("foreground")),
                "minimized": bool(w.get("minimized")),
                "rect": w.get("rect") or {},
            }
            for w in wins
            if not _is_own_ui_title(str(w.get("title") or ""))
        ]
        return {"ok": True, "count": len(visible), "windows": visible[:30]}

    def _tool_inspect_desktop_controls(self, args: dict[str, Any]) -> dict[str, Any]:
        from app.core.sensory_motor import _active_non_studio_window, _collect_uia_elements
        from app.core.window_engine import find_window, list_windows
        hwnd = int(args["hwnd"]) if args.get("hwnd") is not None else 0
        wtitle = str(args.get("window_title") or "").strip()
        win_meta: dict[str, Any] | None = None
        try:
            if hwnd > 0:
                win_meta = next((w for w in list_windows(include_empty_title=False) if int(w.get("hwnd") or 0) == hwnd), {"hwnd": hwnd, "title": wtitle})
            elif wtitle:
                win_meta = find_window(title_pattern=wtitle)
            else:
                win_meta = _active_non_studio_window()
            if not win_meta or not win_meta.get("hwnd"):
                return {"ok": False, "error": f"未找到目标桌面窗口: {wtitle or hwnd or '前景窗口'}"}
            max_el = max(10, min(100, int(args.get("max_elements") or 60)))
            controls = _collect_uia_elements(int(win_meta["hwnd"]), max_elements=max_el * 2)
        except Exception as exc:
            return {"ok": False, "error": f"读取桌面控件失败: {exc}"}
        ctype_filter = str(args.get("control_type") or "").strip().lower()
        search_filter = str(args.get("search_text") or "").strip().lower()
        filtered: list[dict[str, Any]] = []
        for c in controls:
            if ctype_filter and ctype_filter not in str(c.get("control_type") or "").lower():
                continue
            if search_filter:
                hay = f"{c.get('name', '')} {c.get('automation_id', '')} {c.get('class_name', '')}".lower()
                if search_filter not in hay:
                    continue
            filtered.append(c)
            if len(filtered) >= max_el:
                break
        return {
            "ok": True,
            "window": {
                "hwnd": win_meta.get("hwnd"),
                "title": str(win_meta.get("title") or "")[:120],
                "process": str(win_meta.get("process") or ""),
            },
            "count": len(filtered),
            "controls": filtered,
        }

    def _tool_get_runtime_status(self, _: dict[str, Any]) -> dict[str, Any]:
        from app.core.web_engine import check_cdp_status
        recent = db.list_runs(limit=5)
        try:
            cdp = check_cdp_status()
        except Exception:
            cdp = {"connected": False}
        return {
            "ok": True,
            "desktop_busy": runner.is_desktop_busy(),
            "active_runs": runner.active_runs_info(),
            "queue": runner.queue_snapshot(),
            "cdp": cdp,
            "recent_runs": [
                {
                    "id": r.get("id"),
                    "workflow_name": r.get("workflow_name"),
                    "status": r.get("status"),
                    "duration_ms": r.get("duration_ms"),
                    "run_ai_tokens": r.get("run_ai_tokens"),
                    "error_message": str(r.get("error_message") or "")[:120],
                }
                for r in recent
            ],
        }

    def _tool_list_runs(self, args: dict[str, Any]) -> dict[str, Any]:
        wf_id = str(args.get("workflow_id") or "").strip() or None
        status_filter = str(args.get("status") or "").strip().lower()
        limit = max(1, min(30, int(args.get("limit") or 10)))
        rows = db.list_runs(workflow_id=wf_id, limit=min(50, limit * 2 if status_filter else limit))
        if status_filter:
            rows = [r for r in rows if str(r.get("status") or "").lower() == status_filter]
        return {
            "ok": True,
            "runs": [
                {
                    "id": r.get("id"),
                    "workflow_id": r.get("workflow_id"),
                    "workflow_name": r.get("workflow_name"),
                    "status": r.get("status"),
                    "trigger_type": r.get("trigger_type"),
                    "duration_ms": r.get("duration_ms"),
                    "completed_steps": r.get("completed_steps"),
                    "total_steps": r.get("total_steps"),
                    "run_ai_tokens": r.get("run_ai_tokens"),
                    "error_message": str(r.get("error_message") or "")[:200],
                    "started_at": r.get("started_at"),
                }
                for r in rows[:limit]
            ],
        }

    def _tool_diagnose_workflow(self, args: dict[str, Any]) -> dict[str, Any]:
        ident = str(args.get("workflow_id_or_name") or "").strip()
        if ident:
            wf = self._resolve_workflow(ident)
            if not wf:
                return {"ok": False, "error": f"未找到工作流: {ident}"}
            if self.draft_mode:
                return {"ok": True, "workflow_id": wf.id, "name": wf.name, "step_count": len(wf.steps or []), "ready": True, "issues": []}
            diag = static_diagnose_workflow(wf, workflow_id=wf.id, db_override=db)
            return {"ok": True, "workflow_id": wf.id, "name": wf.name, **diag}
        if self.compiled_workflow is not None:
            cw = self.compiled_workflow
            if self.draft_mode:
                return {"ok": True, "name": cw["name"], "step_count": len(cw["steps"]), "ready": True, "issues": []}
            wf_draft = WorkflowCreate(
                name=cw["name"],
                description=cw.get("description", ""),
                steps=cw["steps"],
                variables=dict(cw.get("variables") or {}),
                inputs=[WorkflowInput(**i) for i in (cw.get("inputs") or []) if isinstance(i, dict)],
                outputs=[WorkflowOutput(**o) for o in (cw.get("outputs") or []) if isinstance(o, dict)],
            )
            diag = static_diagnose_workflow(wf_draft, workflow_id=self.existing_workflow_id, db_override=db)
            return {"ok": True, "name": cw["name"], **diag}
        if self.existing_workflow_id and not self.draft_mode:
            wf = db.get_workflow(self.existing_workflow_id)
            if wf:
                diag = static_diagnose_workflow(wf, workflow_id=wf.id, db_override=db)
                return {"ok": True, "workflow_id": wf.id, "name": wf.name, **diag}
        return {"ok": False, "error": "请提供 workflow_id_or_name，或先编译工作流草稿"}

    def _tool_get_recent_execution_trace(self, args: dict[str, Any]) -> dict[str, Any]:
        limit = max(1, min(10, int(args.get("limit") or 3)))
        traces = get_recent_execution_traces(limit=limit)
        return {
            "ok": True,
            "count": len(traces),
            "traces": [
                {
                    "id": t["id"],
                    "goal": t["goal"],
                    "scope": t["scope"],
                    "url": t["url"],
                    "success": t["success"],
                    "steps_used": t["steps_used"],
                    "deterministic_steps": t["deterministic_steps"],
                    "distilled_python": t["distilled_python"],
                    "action_trace": t["action_trace"][:20],
                }
                for t in traces
            ],
        }

    def _tool_diagnose_failed_run(self, args: dict[str, Any]) -> dict[str, Any]:
        run_id = str(args.get("run_id") or "").strip()
        wf_filter = str(args.get("workflow_id") or "").strip()
        run = db.get_run(run_id) if run_id else None
        if run is None:
            recent = db.list_runs(workflow_id=wf_filter or None, limit=25)
            failed = next((r for r in recent if r.get("status") in ("failed", "error")), None)
            if not failed:
                return {"ok": False, "error": "未找到失败的运行记录"}
            run = db.get_run(failed["id"]) or failed

        rid = str(run.get("id") or "")
        wf_id = str(run.get("workflow_id") or "")
        err_msg = str(run.get("error_message") or "")
        logs = run.get("logs") or []
        recent_logs = [
            {"level": l.get("level"), "step": l.get("step_name") or "", "msg": str(l.get("message") or "")[:240]}
            for l in logs[-25:]
        ]
        hay = (err_msg + "\n" + "\n".join(l["msg"] for l in recent_logs)).lower()
        hints: list[str] = []
        if any(k in hay for k in ("遮挡", "intercept", "obscured")):
            hints.append("目标被浮层/弹窗遮挡：请拆分为主 selector + selector_candidates 并排除背景/自身链接（如 :not([href*='/user/self'])），或先点击前置抽屉触发按钮。")
        if any(k in hay for k in ("前置条件未满足", "web_url")):
            hints.append("前置页面/URL 门控未满足：请检查上一步点击是否真正打开了目标页签（例如先展开侧边抽屉再点抽屉内链接）。")
        if any(k in hay for k in ("超时", "未找到匹配元素", "未找到输入框")):
            hints.append("元素定位超时：建议先调用 inspect_live_page 读取当前真实 DOM 选择器，或为触发步骤补充 until_selector 收敛目标出现。")
        if any(k in hay for k in ("token 预算", "budget")):
            hints.append("已触发 AI Token 预算熔断：建议把重复步骤蒸馏固化为零 AI 确定性步骤，或在流程设置中调整 ai_token_budget。")
        if any(k in hay for k in ("登录", "验证", "403", "429")):
            hints.append("命中登录态或访问限制：请增加 ctx.check_web(..., match_mode='visible', wait_ms=2500) + remote_takeover 人工接管，并调大网页动作间隔。")
        if not hints:
            hints.append("请结合失败步骤日志与当前流程脚本核对选择器、前置条件与循环返回模式（return_mode='auto'）。")

        wf = db.get_workflow(wf_id) if wf_id else None
        wf_code = ""
        if wf and wf.steps:
            try:
                wf_code = steps_to_python(wf.steps)[:4500]
            except Exception:
                wf_code = ""
        return {
            "ok": True,
            "run_id": rid,
            "workflow_id": wf_id,
            "workflow_name": run.get("workflow_name") or (wf.name if wf else ""),
            "status": run.get("status"),
            "current_step": run.get("current_step") or "",
            "error_message": err_msg,
            "diagnosis_hints": hints,
            "recent_logs": recent_logs,
            "step_metrics": db.get_run_step_metrics(rid) if rid else [],
            "workflow_python_code": wf_code,
        }

    def _tool_save_memory(self, args: dict[str, Any]) -> dict[str, Any]:
        if not self.allow_mutations:
            return {"ok": False, "error": "当前只读模式不允许写入记忆"}
        key = str(args.get("key") or "").strip()
        content = str(args.get("content") or "").strip()
        kind = str(args.get("kind") or "preference").strip()
        if kind not in ("preference", "rule", "env"):
            kind = "preference"
        if not key or not content:
            return {"ok": False, "error": "key 与 content 不能为空"}
        if any(tok in content.lower() for tok in ("password", "api_key", "secret", "sk-")):
            return {"ok": False, "error": "记忆库禁止保存密码或密钥，请使用系统保险箱"}
        saved = db.upsert_assistant_memory(key, content, kind=kind)
        self.saved_memories.append({"key": saved["key"], "content": saved["content"], "kind": saved["kind"]})
        return {"ok": True, "memory": self.saved_memories[-1]}


def serialize_artifacts(kit: ArchitectToolkit) -> dict[str, Any]:
    """Build UI-friendly summary of tables, sub-workflows & schedules created or planned during planning."""
    return {
        "created_tables": kit.created_tables,
        "updated_tables": kit.updated_tables,
        "created_workflows": kit.created_workflows,
        "created_schedules": kit.created_schedules,
        "updated_schedules": kit.updated_schedules,
        "planned_schedules": kit.planned_schedules,
    }
