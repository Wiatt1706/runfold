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

MCP_PROTOCOL_VERSION = "2024-11-05"

_READ_ONLY_TOOLS = frozenset({
    "runfold_context_snapshot",
    "runfold_observe_desktop",
    "runfold_inspect_live_page",
    "runfold_verify_web_selector",
    "runfold_list_workflows",
    "runfold_preview_workflow",
    "runfold_diagnose_workflow",
    "runfold_list_tables",
    "runfold_find_pool_rows",
    "runfold_list_schedules",
    "runfold_list_memories",
})

MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "runfold_context_snapshot",
        "description": "获取当前桌面活动窗口摘要，并按关键词召回最相关的流程、多维数据池和用户规则记忆（不截取整屏图像）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "用于召回相关流程与数据表的检索词"},
            },
        },
    },
    {
        "name": "runfold_observe_desktop",
        "description": "获取当前前景窗口与可交互 UIA 控件树摘要（默认零视觉截图，可选附带压缩画面预览）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_screenshot": {"type": "boolean", "description": "仅当控件树不足时传 true"},
                "max_width": {"type": "integer", "minimum": 480, "maximum": 1920},
            },
        },
    },
    {
        "name": "runfold_list_workflows",
        "description": "列出 Runfold 中已保存的工作流 ID、名称、步骤数和最近运行状态。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "runfold_preview_workflow",
        "description": "静态预演指定工作流的潜在影响（循环上限、表读写、设备动作、人工协助），不执行真实操作。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workflow_id": {"type": "string"},
                "max_items": {"type": "integer", "minimum": 1, "maximum": 3},
            },
            "required": ["workflow_id"],
        },
    },
    {
        "name": "runfold_run_workflow",
        "description": "排队或启动一个已保存的 Runfold 工作流，返回 run_id。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workflow_id": {"type": "string"},
                "variables": {"type": "object"},
            },
            "required": ["workflow_id"],
        },
    },
    {
        "name": "runfold_list_tables",
        "description": "列出所有多维数据池的名称、消费模式、可用行数与字段 Schema。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "runfold_find_pool_rows",
        "description": "在指定多维数据池中按字段等值检索记录（常用于去重或状态核对）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "table_name": {"type": "string"},
                "field_key": {"type": "string"},
                "value": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 20},
            },
            "required": ["table_name", "field_key", "value"],
        },
    },
    {
        "name": "runfold_push_pool_rows",
        "description": "向多维数据池追加一条或多条结构化记录。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "table_name": {"type": "string"},
                "rows": {"type": "array", "items": {"type": "object"}},
            },
            "required": ["table_name", "rows"],
        },
    },
    {
        "name": "runfold_execute_now",
        "description": "立即在本机网页或桌面执行一次性操作任务（结构优先、支持后台静默 UIA，不保存临时流程）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "goal": {"type": "string"},
                "scope": {"type": "string", "enum": ["auto", "web", "desktop"]},
                "url": {"type": "string"},
                "window_title": {"type": "string"},
                "max_steps": {"type": "integer", "minimum": 1, "maximum": 20},
                "silent_desktop": {"type": "boolean"},
            },
            "required": ["goal"],
        },
    },
    {
        "name": "runfold_list_memories",
        "description": "查看当前持久化保存的助手偏好与业务规则记忆。",
        "inputSchema": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 50}},
        },
    },
    {
        "name": "runfold_save_memory",
        "description": "保存一条非敏感的助手偏好或业务规则记忆（禁止写入密钥或密码）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "key": {"type": "string"},
                "content": {"type": "string"},
                "kind": {"type": "string", "enum": ["preference", "rule", "env"]},
            },
            "required": ["key", "content"],
        },
    },
    {
        "name": "runfold_inspect_live_page",
        "description": "只读探测本机浏览器（CDP）当前打开页面的标签页、唯一性排序的 DOM 选择器、列表卡片与可见文本。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "cdp_url": {"type": "string"},
                "tab_index": {"type": "integer"},
                "tab_match": {"type": "string"},
                "search_text": {"type": "string"},
            },
        },
    },
    {
        "name": "runfold_verify_web_selector",
        "description": "在本机浏览器（CDP）上只读验证主选择器和候选选择器的命中数、可见性与是否被遮挡。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "selector": {"type": "string"},
                "selector_candidates": {"type": "array", "items": {"type": "string"}},
                "tab_index": {"type": "integer"},
                "tab_match": {"type": "string"},
                "cdp_url": {"type": "string"},
            },
            "required": ["selector"],
        },
    },
    {
        "name": "runfold_diagnose_workflow",
        "description": "对已保存工作流运行静态体检，检查缺表、缺子流程、空选择器与并发通道。",
        "inputSchema": {
            "type": "object",
            "properties": {"workflow_id": {"type": "string"}},
            "required": ["workflow_id"],
        },
    },
    {
        "name": "runfold_create_table",
        "description": "创建新的多维数据池（字段 Schema、消费模式与可选初始行）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "description": {"type": "string"},
                "mode": {"type": "string", "enum": ["consume_once", "cycle", "random"]},
                "fields": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "field_key": {"type": "string"},
                            "field_type": {"type": "string"},
                        },
                        "required": ["name", "field_key"],
                    },
                },
                "initial_rows": {"type": "array", "items": {"type": "object"}},
            },
            "required": ["name", "mode", "fields"],
        },
    },
    {
        "name": "runfold_list_schedules",
        "description": "列出所有已配置的定时任务及其状态与下次触发时间。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "runfold_create_schedule",
        "description": "为指定工作流创建一个定时任务（cron / interval / once）并同步调度器。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workflow_id": {"type": "string"},
                "name": {"type": "string"},
                "trigger_type": {"type": "string", "enum": ["cron", "interval", "once"]},
                "cron_expr": {"type": "string"},
                "interval_seconds": {"type": "integer"},
                "run_at": {"type": "string"},
                "enabled": {"type": "boolean"},
                "variables": {"type": "object"},
            },
            "required": ["workflow_id", "name", "trigger_type"],
        },
    },
    {
        "name": "runfold_update_schedule",
        "description": "启停或修改已有定时任务的触发规则并同步调度器。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "schedule_id": {"type": "string"},
                "name": {"type": "string"},
                "enabled": {"type": "boolean"},
                "trigger_type": {"type": "string", "enum": ["cron", "interval", "once"]},
                "cron_expr": {"type": "string"},
                "interval_seconds": {"type": "integer"},
                "run_at": {"type": "string"},
            },
            "required": ["schedule_id"],
        },
    },
]


class RunfoldMCPServer:
    """Stateless JSON-RPC 2.0 MCP server delegating to Runfold's verified core primitives."""

    def __init__(self, *, read_only: bool = False) -> None:
        self.read_only = read_only

    def list_tools(self) -> list[dict[str, Any]]:
        if not self.read_only:
            return list(MCP_TOOLS)
        return [t for t in MCP_TOOLS if t["name"] in _READ_ONLY_TOOLS]

    def call_tool(self, name: str, args: dict[str, Any] | None = None) -> tuple[dict[str, Any], bool]:
        payload = args if isinstance(args, dict) else {}
        if self.read_only and name not in _READ_ONLY_TOOLS:
            return {"ok": False, "error": f"当前 MCP 服务运行在只读模式，禁止调用 {name}"}, True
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
        method = str(msg.get("method") or "")
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}

        # JSON-RPC notifications (no id) must not emit responses.
        if req_id is None:
            return None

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
            return self._result(req_id, {
                "content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False, default=str)}],
                "isError": is_err,
            })
        return self._error(req_id, -32601, f"Method not found: {method}")

    @staticmethod
    def _result(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    @staticmethod
    def _error(req_id: Any, code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}

    def _tool_runfold_context_snapshot(self, args: dict[str, Any]) -> dict[str, Any]:
        snap = get_sensory_motor().capture_context_snapshot(str(args.get("prompt") or ""))
        return {
            "ok": True,
            "active_window": snap.active_window,
            "top_workflows": snap.top_workflows,
            "top_tables": snap.top_tables,
            "memories": snap.memories,
            "recent_runs": snap.recent_runs,
        }

    def _tool_runfold_observe_desktop(self, args: dict[str, Any]) -> dict[str, Any]:
        include_shot = bool(args.get("include_screenshot", False))
        max_width = max(480, min(1920, int(args.get("max_width") or 1280)))
        obs = get_sensory_motor().observe_desktop(
            include_screenshot=include_shot,
            max_width=max_width,
        )
        return {"ok": True, **obs}

    def _tool_runfold_list_workflows(self, _: dict[str, Any]) -> dict[str, Any]:
        items = [
            {
                "id": w.id,
                "name": w.name,
                "description": w.description,
                "step_count": len(w.steps or []),
                "last_run_status": w.last_run_status,
            }
            for w in db.list_workflows()[:50]
        ]
        return {"ok": True, "workflows": items}

    def _tool_runfold_preview_workflow(self, args: dict[str, Any]) -> dict[str, Any]:
        wf_id = str(args.get("workflow_id") or "").strip()
        wf = db.get_workflow(wf_id) if wf_id else None
        if not wf:
            return {"ok": False, "error": f"工作流不存在: {wf_id}"}
        cap = max(1, min(3, int(args.get("max_items") or 1)))
        return preview_workflow(wf, cap)

    def _tool_runfold_run_workflow(self, args: dict[str, Any]) -> dict[str, Any]:
        wf_id = str(args.get("workflow_id") or "").strip()
        wf = db.get_workflow(wf_id) if wf_id else None
        if not wf:
            return {"ok": False, "error": f"工作流不存在: {wf_id}"}
        variables = args.get("variables") if isinstance(args.get("variables"), dict) else {}
        run_id = runner.start_workflow_async(wf, override_vars=variables, trigger_type="mcp")
        return {"ok": True, "run_id": run_id, "workflow_id": wf.id, "workflow_name": wf.name}

    def _tool_runfold_list_tables(self, _: dict[str, Any]) -> dict[str, Any]:
        tables = [
            {
                "id": p["id"],
                "name": p["name"],
                "mode": p.get("mode", "consume_once"),
                "total_count": p.get("total_count", 0),
                "available_count": p.get("available_count", 0),
                "fields": [
                    {"name": f.get("name"), "field_key": f.get("field_key"), "field_type": f.get("field_type")}
                    for f in (p.get("fields") or [])
                ],
            }
            for p in db.list_pools()[:50]
        ]
        return {"ok": True, "tables": tables}

    def _tool_runfold_find_pool_rows(self, args: dict[str, Any]) -> dict[str, Any]:
        table = str(args.get("table_name") or "").strip()
        fkey = str(args.get("field_key") or "").strip()
        value = str(args.get("value") or "")
        limit = max(1, min(20, int(args.get("limit") or 5)))
        if not table or not fkey:
            return {"ok": False, "error": "table_name 与 field_key 必填"}
        rows = db.find_pool_rows(table, field_ident=fkey, value=value, limit=limit)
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
        if scope not in ("auto", "web", "desktop"):
            scope = "auto"
        max_steps = max(1, min(20, int(args.get("max_steps") or 10)))
        res = runner.run_ephemeral_agent(
            goal=goal,
            scope=scope,
            url=url,
            window_title=str(args.get("window_title") or "").strip(),
            max_steps=max_steps,
            vision_mode="structure_first",
            silent_desktop=bool(args.get("silent_desktop", True)),
        )
        return {
            "ok": bool(res.get("success")),
            "summary": res.get("summary", ""),
            "steps_used": res.get("steps_used", 0),
            "tokens_used": res.get("tokens_used", 0),
            "structure_only_steps": res.get("structure_only_steps", 0),
            "vision_frames_used": res.get("vision_frames_used", 0),
            "needs_review": bool(res.get("needs_review", False)),
            "data": res.get("data") or {},
        }

    def _tool_runfold_list_memories(self, args: dict[str, Any]) -> dict[str, Any]:
        limit = max(1, min(50, int(args.get("limit") or 30)))
        return {"ok": True, "memories": db.list_assistant_memories(limit=limit)}

    def _tool_runfold_save_memory(self, args: dict[str, Any]) -> dict[str, Any]:
        key = str(args.get("key") or "").strip()
        content = str(args.get("content") or "").strip()
        kind = str(args.get("kind") or "preference").strip()
        if kind not in ("preference", "rule", "env"):
            kind = "preference"
        if any(tok in content.lower() for tok in ("password", "api_key", "secret", "sk-")):
            return {"ok": False, "error": "记忆库禁止保存密码或密钥"}
        saved = db.upsert_assistant_memory(key, content, kind=kind)
        return {"ok": True, "memory": saved}

    def _tool_runfold_inspect_live_page(self, args: dict[str, Any]) -> dict[str, Any]:
        from app.core.trace_distiller import inspect_live_browser_page
        return inspect_live_browser_page(
            cdp_url=str(args.get("cdp_url") or "http://127.0.0.1:9222").strip() or "http://127.0.0.1:9222",
            tab_index=int(args["tab_index"]) if args.get("tab_index") is not None else None,
            tab_match=str(args.get("tab_match") or "").strip(),
            search_text=str(args.get("search_text") or "").strip(),
        )

    def _tool_runfold_verify_web_selector(self, args: dict[str, Any]) -> dict[str, Any]:
        from app.core.trace_distiller import verify_web_selector_over_cdp
        return verify_web_selector_over_cdp(
            str(args.get("selector") or "").strip(),
            cdp_url=str(args.get("cdp_url") or "http://127.0.0.1:9222").strip() or "http://127.0.0.1:9222",
            tab_index=int(args["tab_index"]) if args.get("tab_index") is not None else None,
            tab_match=str(args.get("tab_match") or "").strip(),
            selector_candidates=[str(c) for c in (args.get("selector_candidates") or []) if str(c or "").strip()],
        )

    def _tool_runfold_diagnose_workflow(self, args: dict[str, Any]) -> dict[str, Any]:
        from app.core.diagnostics import diagnose_workflow
        wf_id = str(args.get("workflow_id") or "").strip()
        wf = db.get_workflow(wf_id) if wf_id else None
        if not wf:
            return {"ok": False, "error": f"工作流不存在: {wf_id}"}
        return {"ok": True, "workflow_id": wf.id, "name": wf.name, **diagnose_workflow(wf, workflow_id=wf.id)}

    def _tool_runfold_create_table(self, args: dict[str, Any]) -> dict[str, Any]:
        from app.core.ai_tools import ArchitectToolkit
        return ArchitectToolkit(allow_mutations=True).execute("create_table", args)

    def _tool_runfold_list_schedules(self, _: dict[str, Any]) -> dict[str, Any]:
        from app.core.ai_tools import ArchitectToolkit
        return ArchitectToolkit(allow_mutations=False).execute("list_schedules", {})

    def _tool_runfold_create_schedule(self, args: dict[str, Any]) -> dict[str, Any]:
        from app.core.ai_tools import ArchitectToolkit
        return ArchitectToolkit(allow_mutations=True).execute("plan_schedule", {**args, "create_now": True})

    def _tool_runfold_update_schedule(self, args: dict[str, Any]) -> dict[str, Any]:
        from app.core.ai_tools import ArchitectToolkit
        return ArchitectToolkit(allow_mutations=True).execute(
            "update_schedule",
            {**args, "schedule_id_or_name": str(args.get("schedule_id") or "").strip()},
        )


def serve_stdio(*, read_only: bool = False) -> None:
    """Serve MCP JSON-RPC 2.0 line-delimited messages over stdin/stdout."""
    if hasattr(sys.stdin, "reconfigure"):
        try:
            sys.stdin.reconfigure(encoding="utf-8")
        except Exception:
            pass
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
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
    opts = parser.parse_args()
    serve_stdio(read_only=opts.read_only)
