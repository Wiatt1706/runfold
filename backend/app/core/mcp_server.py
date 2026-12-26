"""Built-in Model Context Protocol (MCP) Server for Runfold (stdio + HTTP JSON-RPC 2.0)."""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

from app.config import APP_VERSION
from app.core.rehearsal import preview_workflow
from app.core.runner import runner
from app.core.sensory_motor import get_sensory_motor
from app.database import db
from app.engine.tool_schema import array_prop, mcp_tool, prop

MCP_PROTOCOL_VERSION = "2024-11-05"

_READ_ONLY_TOOLS = frozenset({
    "runfold_context_snapshot", "runfold_observe_desktop", "runfold_inspect_live_page",
    "runfold_verify_web_selector", "runfold_list_workflows", "runfold_preview_workflow",
    "runfold_diagnose_workflow", "runfold_list_tables", "runfold_find_pool_rows",
    "runfold_list_schedules", "runfold_list_memories",
})

MCP_TOOLS: list[dict[str, Any]] = [
    mcp_tool("runfold_context_snapshot", "获取当前桌面活动窗口摘要，并按关键词召回最相关的流程、多维数据池和用户规则记忆（不截取整屏图像）。",
             {"prompt": prop("string", "用于召回相关流程与数据表的检索词")}),
    mcp_tool("runfold_observe_desktop", "获取当前前景窗口与可交互 UIA 控件树摘要（默认零视觉截图，可选附带压缩画面预览）。",
             {"include_screenshot": prop("boolean", "仅当控件树不足时传 true"), "max_width": prop("integer", minimum=480, maximum=1920)}),
    mcp_tool("runfold_list_workflows", "列出 Runfold 中已保存的工作流 ID、名称、步骤数和最近运行状态。"),
    mcp_tool("runfold_preview_workflow", "静态预演指定工作流的潜在影响（循环上限、表读写、设备动作、人工协助），不执行真实操作。",
             {"workflow_id": prop("string"), "max_items": prop("integer", minimum=1, maximum=3)}, ["workflow_id"]),
    mcp_tool("runfold_run_workflow", "排队或启动一个已保存的 Runfold 工作流，返回 run_id。",
             {"workflow_id": prop("string"), "variables": prop("object")}, ["workflow_id"]),
    mcp_tool("runfold_list_tables", "列出所有多维数据池的名称、消费模式、可用行数与字段 Schema。"),
    mcp_tool("runfold_find_pool_rows", "在指定多维数据池中按字段等值检索记录（常用于去重或状态核对）。",
             {"table_name": prop("string"), "field_key": prop("string"), "value": prop("string"),
              "limit": prop("integer", minimum=1, maximum=20)}, ["table_name", "field_key", "value"]),
    mcp_tool("runfold_push_pool_rows", "向多维数据池追加一条或多条结构化记录。",
             {"table_name": prop("string"), "rows": array_prop(prop("object"))}, ["table_name", "rows"]),
    mcp_tool("runfold_execute_now", "立即在本机网页或桌面执行一次性操作任务（结构优先、支持后台静默 UIA，不保存临时流程）。",
             {"goal": prop("string"), "scope": prop("string", enum=["auto", "web", "desktop"]),
              "url": prop("string"), "window_title": prop("string"),
              "max_steps": prop("integer", minimum=1, maximum=20), "silent_desktop": prop("boolean")}, ["goal"]),
    mcp_tool("runfold_list_memories", "查看当前持久化保存的助手偏好与业务规则记忆。",
             {"limit": prop("integer", minimum=1, maximum=50)}),
    mcp_tool("runfold_save_memory", "保存一条非敏感的助手偏好或业务规则记忆（禁止写入密钥或密码）。",
             {"key": prop("string"), "content": prop("string"), "kind": prop("string", enum=["preference", "rule", "env"])},
             ["key", "content"]),
    mcp_tool("runfold_inspect_live_page", "只读探测本机浏览器（CDP）当前打开页面的标签页、唯一性排序的 DOM 选择器、列表卡片与可见文本。",
             {"cdp_url": prop("string"), "tab_index": prop("integer"), "tab_match": prop("string"), "search_text": prop("string")}),
    mcp_tool("runfold_verify_web_selector", "在本机浏览器（CDP）上只读验证主选择器和候选选择器的命中数、可见性与是否被遮挡。",
             {"selector": prop("string"), "selector_candidates": array_prop(prop("string")),
              "tab_index": prop("integer"), "tab_match": prop("string"), "cdp_url": prop("string")}, ["selector"]),
    mcp_tool("runfold_diagnose_workflow", "对已保存工作流运行静态体检，检查缺表、缺子流程、空选择器与并发通道。",
             {"workflow_id": prop("string")}, ["workflow_id"]),
    mcp_tool("runfold_create_table", "创建新的多维数据池（字段 Schema、消费模式与可选初始行）。",
             {"name": prop("string"), "description": prop("string"), "mode": prop("string", enum=["consume_once", "cycle", "random"]),
              "fields": array_prop({"type": "object", "properties": {"name": prop("string"), "field_key": prop("string"), "field_type": prop("string")},
                                    "required": ["name", "field_key"]}),
              "initial_rows": array_prop(prop("object"))}, ["name", "mode", "fields"]),
    mcp_tool("runfold_list_schedules", "列出所有已配置的定时任务及其状态与下次触发时间。"),
    mcp_tool("runfold_create_schedule", "为指定工作流创建一个定时/事件触发任务（cron / interval / once / file_watch / window_watch）并同步调度器。",
             {"workflow_id": prop("string"), "name": prop("string"), "trigger_type": prop("string", enum=["cron", "interval", "once", "file_watch", "window_watch"]),
              "cron_expr": prop("string"), "interval_seconds": prop("integer"), "run_at": prop("string"), "event_config": prop("object"),
              "enabled": prop("boolean"), "variables": prop("object")}, ["workflow_id", "name", "trigger_type"]),
    mcp_tool("runfold_update_schedule", "启停或修改已有定时/事件触发任务的触发规则并同步调度器。",
             {"schedule_id": prop("string"), "name": prop("string"), "enabled": prop("boolean"),
              "trigger_type": prop("string", enum=["cron", "interval", "once", "file_watch", "window_watch"]),
              "cron_expr": prop("string"), "interval_seconds": prop("integer"), "run_at": prop("string"), "event_config": prop("object")}, ["schedule_id"]),
]

# Delegate identical platform operations directly to ArchitectToolkit to avoid duplicated tool logic.
_TOOLKIT_DELEGATES: dict[str, tuple[str, bool, Callable[[dict[str, Any]], dict[str, Any]]]] = {
    "runfold_list_workflows": ("list_workflows", False, lambda _: {}),
    "runfold_list_tables": ("list_tables", False, lambda _: {}),
    "runfold_diagnose_workflow": ("diagnose_workflow", False, lambda a: {"workflow_id_or_name": str(a.get("workflow_id") or "").strip()}),
    "runfold_create_table": ("create_table", True, lambda a: a),
    "runfold_list_schedules": ("list_schedules", False, lambda _: {}),
    "runfold_create_schedule": ("plan_schedule", True, lambda a: {**a, "create_now": True}),
    "runfold_update_schedule": ("update_schedule", True, lambda a: {**a, "schedule_id_or_name": str(a.get("schedule_id") or "").strip()}),
    "runfold_inspect_live_page": ("inspect_live_page", False, lambda a: a),
    "runfold_verify_web_selector": ("verify_web_selector", False, lambda a: a),
}


class RunfoldMCPServer:
    """Stateless JSON-RPC 2.0 MCP server delegating to Runfold's verified core primitives & ArchitectToolkit."""

    def __init__(self, *, read_only: bool = False) -> None:
        self.read_only = read_only

    def list_tools(self) -> list[dict[str, Any]]:
        return list(MCP_TOOLS) if not self.read_only else [t for t in MCP_TOOLS if t["name"] in _READ_ONLY_TOOLS]

    def call_tool(self, name: str, args: dict[str, Any] | None = None) -> tuple[dict[str, Any], bool]:
        payload = args if isinstance(args, dict) else {}
        if self.read_only and name not in _READ_ONLY_TOOLS:
            return {"ok": False, "error": f"当前 MCP 服务运行在只读模式，禁止调用 {name}"}, True
        if name in _TOOLKIT_DELEGATES:
            target, allow_mut, transform = _TOOLKIT_DELEGATES[name]
            try:
                from app.core.ai_tools import ArchitectToolkit
                res = ArchitectToolkit(allow_mutations=allow_mut).execute(target, transform(payload))
                return res, not bool(res.get("ok", True))
            except Exception as exc:
                return {"ok": False, "error": str(exc)}, True
        handler: Optional[Callable[[dict[str, Any]], dict[str, Any]]] = getattr(self, f"_tool_{name}", None)
        if not handler:
            return {"ok": False, "error": f"未知 MCP 工具: {name}"}, True
        try:
            res = handler(payload)
            return res, not bool(res.get("ok", True))
        except Exception as exc:
            return {"ok": False, "error": str(exc)}, True

    def handle_message(self, msg: Any) -> Optional[dict[str, Any]]:
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            return self._error(msg.get("id") if isinstance(msg, dict) else None, -32600, "Invalid JSON-RPC 2.0 request")
        req_id = msg.get("id")
        if req_id is None:
            return None
        method = str(msg.get("method") or "")
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        if method == "initialize":
            return self._result(req_id, {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "runfold", "version": APP_VERSION},
            })
        if method == "ping":
            return self._result(req_id, {})
        if method == "tools/list":
            return self._result(req_id, {"tools": self.list_tools()})
        if method == "tools/call":
            tname = str(params.get("name") or "")
            targs = params.get("arguments")
            if targs is not None and not isinstance(targs, dict):
                return self._error(req_id, -32602, "Tool arguments must be a JSON object")
            out, is_err = self.call_tool(tname, targs or {})
            return self._result(req_id, {"content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False, default=str)}], "isError": is_err})
        return self._error(req_id, -32601, f"Method not found: {method}")

    @staticmethod
    def _result(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    @staticmethod
    def _error(req_id: Any, code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}

    def _tool_runfold_context_snapshot(self, args: dict[str, Any]) -> dict[str, Any]:
        snap = get_sensory_motor().capture_context_snapshot(str(args.get("prompt") or ""))
        return {"ok": True, "active_window": snap.active_window, "top_workflows": snap.top_workflows,
                "top_tables": snap.top_tables, "memories": snap.memories, "recent_runs": snap.recent_runs}

    def _tool_runfold_observe_desktop(self, args: dict[str, Any]) -> dict[str, Any]:
        obs = get_sensory_motor().observe_desktop(
            include_screenshot=bool(args.get("include_screenshot", False)),
            max_width=max(480, min(1920, int(args.get("max_width") or 1280))),
        )
        return {"ok": True, **obs}

    def _tool_runfold_preview_workflow(self, args: dict[str, Any]) -> dict[str, Any]:
        wf_id = str(args.get("workflow_id") or "").strip()
        wf = db.get_workflow(wf_id) if wf_id else None
        if not wf:
            return {"ok": False, "error": f"工作流不存在: {wf_id}"}
        return preview_workflow(wf, max(1, min(3, int(args.get("max_items") or 1))))

    def _tool_runfold_run_workflow(self, args: dict[str, Any]) -> dict[str, Any]:
        wf_id = str(args.get("workflow_id") or "").strip()
        wf = db.get_workflow(wf_id) if wf_id else None
        if not wf:
            return {"ok": False, "error": f"工作流不存在: {wf_id}"}
        variables = args.get("variables") if isinstance(args.get("variables"), dict) else {}
        return {"ok": True, "run_id": runner.start_workflow_async(wf, override_vars=variables, trigger_type="mcp"),
                "workflow_id": wf.id, "workflow_name": wf.name}

    def _tool_runfold_find_pool_rows(self, args: dict[str, Any]) -> dict[str, Any]:
        table, fkey = str(args.get("table_name") or "").strip(), str(args.get("field_key") or "").strip()
        if not table or not fkey:
            return {"ok": False, "error": "table_name 与 field_key 必填"}
        rows = db.find_pool_rows(table, field_ident=fkey, value=str(args.get("value") or ""),
                                 limit=max(1, min(20, int(args.get("limit") or 5))))
        return {"ok": True, "found": bool(rows), "rows": rows}

    def _tool_runfold_push_pool_rows(self, args: dict[str, Any]) -> dict[str, Any]:
        table = str(args.get("table_name") or "").strip()
        rows = [r for r in (args.get("rows") or []) if isinstance(r, dict)][:200]
        if not table or not rows:
            return {"ok": False, "error": "table_name 与非空 rows 数组必填"}
        res = db.push_pool_items(table, rows, summary=True)
        return {"ok": True, "added": res["added"], "table": res["pool"]["name"]}

    def _tool_runfold_execute_now(self, args: dict[str, Any]) -> dict[str, Any]:
        goal = str(args.get("goal") or "").strip()
        if not goal:
            return {"ok": False, "error": "goal 不能为空"}
        url = str(args.get("url") or "").strip()
        if url:
            parsed = urlsplit(url)
            if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None:
                return {"ok": False, "error": "仅支持不带登录信息的 HTTP/HTTPS 网址"}
        scope = str(args.get("scope") or "auto").strip().lower()
        res = runner.run_ephemeral_agent(
            goal=goal, scope=scope if scope in ("auto", "web", "desktop") else "auto",
            url=url, window_title=str(args.get("window_title") or "").strip(),
            max_steps=max(1, min(20, int(args.get("max_steps") or 10))),
            vision_mode="structure_first", silent_desktop=bool(args.get("silent_desktop", True)),
        )
        return {"ok": bool(res.get("success")), "summary": res.get("summary", ""), "steps_used": res.get("steps_used", 0),
                "tokens_used": res.get("tokens_used", 0), "structure_only_steps": res.get("structure_only_steps", 0),
                "vision_frames_used": res.get("vision_frames_used", 0), "needs_review": bool(res.get("needs_review", False)),
                "data": res.get("data") or {}}

    def _tool_runfold_list_memories(self, args: dict[str, Any]) -> dict[str, Any]:
        return {"ok": True, "memories": db.list_assistant_memories(limit=max(1, min(50, int(args.get("limit") or 30))))}

    def _tool_runfold_save_memory(self, args: dict[str, Any]) -> dict[str, Any]:
        key, content = str(args.get("key") or "").strip(), str(args.get("content") or "").strip()
        kind = str(args.get("kind") or "preference").strip()
        if any(tok in content.lower() for tok in ("password", "api_key", "secret", "sk-")):
            return {"ok": False, "error": "记忆库禁止保存密码或密钥"}
        return {"ok": True, "memory": db.upsert_assistant_memory(key, content, kind=kind if kind in ("preference", "rule", "env") else "preference")}


def serve_stdio(*, read_only: bool = False) -> None:
    """Serve MCP JSON-RPC 2.0 line-delimited messages over stdin/stdout."""
    for stream in (sys.stdin, sys.stdout):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except Exception:
                pass
    server = RunfoldMCPServer(read_only=read_only)
    for raw in sys.stdin:
        line = raw.lstrip("\ufeff").strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            resp = server._error(None, -32700, "Parse error")
        else:
            resp = server.handle_message(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Runfold MCP Server (stdio)")
    parser.add_argument("--read-only", action="store_true", help="Only expose read-only inspection tools")
    serve_stdio(read_only=parser.parse_args().read_only)
