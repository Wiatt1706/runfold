"""One set of tool contracts for model proposals and local replay."""
from __future__ import annotations

from typing import Any, Callable
from urllib.parse import urlsplit

from app.core.run_context import StopRequestedError
from app.core.sensory_motor import get_sensory_motor
from app.core.vision_engine import click_patch_unchanged
from app.database import db
from app.engine.action_contract import ContractAssessment, evaluate_action_contract


def build_agent_tools(
    *,
    is_web: bool,
    allow_human: bool,
    allow_pool: bool = True,
    include_uia: bool = False,
    allow_vision_escalation: bool = False,
) -> list[dict[str, Any]]:
    tools: list[dict[str, Any]] = []
    if is_web:
        tools.extend([
            {
                "type": "function",
                "function": {
                    "name": "web_click",
                    "description": "点击当前网页中指定编号 element_id 的可交互元素（对应红色数字角标）",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "element_id": {"type": "integer", "description": "元素编号"},
                            "reason": {"type": "string", "description": "点击原因"},
                        },
                        "required": ["element_id"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "web_input",
                    "description": "向指定编号 element_id 的输入框或富文本私信框输入文本（自动拟人键入，兼容 contenteditable）",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "element_id": {"type": "integer", "description": "输入框编号"},
                            "text": {"type": "string", "description": "要输入的文本内容"},
                            "clear_before": {"type": "boolean", "description": "输入前是否清空，默认 true"},
                            "press_enter": {"type": "boolean", "description": "输入后是否按回车发送，默认 false"},
                        },
                        "required": ["element_id", "text"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "web_scroll",
                    "description": "滚动当前网页以查看更多内容或按钮",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "direction": {"type": "string", "enum": ["down", "up"]},
                            "amount": {"type": "integer", "description": "滚动像素，默认 550"},
                        },
                        "required": ["direction"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "web_press_key",
                    "description": "在当前网页发送单个按键，如 Escape、Enter、Tab",
                    "parameters": {
                        "type": "object",
                        "properties": {"key": {"type": "string"}},
                        "required": ["key"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "web_goto",
                    "description": "跳转到指定 HTTP/HTTPS 网址",
                    "parameters": {
                        "type": "object",
                        "properties": {"url": {"type": "string"}},
                        "required": ["url"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "web_back",
                    "description": "浏览器后退到上一页",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "web_list_tabs",
                    "description": "查看当前浏览器所有打开的标签页索引、标题和 URL",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "web_switch_tab",
                    "description": "切换到指定索引或标题关键字的浏览器标签页，或关闭当前标签页",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "index": {"type": "integer", "description": "标签页索引（从0开始）"},
                            "match": {"type": "string", "description": "标题或URL匹配关键字"},
                            "close_current": {"type": "boolean", "description": "设为 true 关闭当前标签页并返回原标签页"},
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "web_extract",
                    "description": "读取当前网页中指定元素（按 element_id 或 CSS/文本选择器）的文本或属性内容，便于核对数据与提取结果",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "element_id": {"type": "integer", "description": "可选：元素编号"},
                            "selector": {"type": "string", "description": "可选：CSS/Playwright 选择器（不填 element_id 时使用）"},
                            "attr_name": {"type": "string", "description": "可选：提取属性名（如 href/value），留空提取可见文本"},
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "web_click_selector",
                    "description": "兜底工具：当某可见按钮未出现在 element_id 列表时，直接用选择器或 text=可见文字 点击",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "selector": {"type": "string", "description": "Playwright 选择器，如 text=确定 或 button:has-text(\"提交\")"},
                            "reason": {"type": "string", "description": "点击原因"},
                        },
                        "required": ["selector"],
                    },
                },
            },
        ])
    else:
        tools.extend([
            {
                "type": "function",
                "function": {
                    "name": "desktop_click",
                    "description": "点击桌面截图中的指定像素坐标 (x, y)",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "x": {"type": "integer"},
                            "y": {"type": "integer"},
                            "button": {"type": "string", "enum": ["left", "right"]},
                            "clicks": {"type": "integer"},
                        },
                        "required": ["x", "y"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "desktop_type",
                    "description": "在当前聚焦位置输入文本",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "text": {"type": "string"},
                            "press_enter": {"type": "boolean"},
                        },
                        "required": ["text"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "desktop_hotkey",
                    "description": "按下组合快捷键，如 ctrl+w 或 alt+tab",
                    "parameters": {
                        "type": "object",
                        "properties": {"keys": {"type": "string"}},
                        "required": ["keys"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "desktop_list_windows",
                    "description": "列出当前电脑上所有可见桌面窗口标题与进程名，避免找错窗口",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "desktop_activate_window",
                    "description": "切换并置顶指定标题或进程名的桌面窗口",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "title_pattern": {"type": "string", "description": "窗口标题关键字"},
                            "process_pattern": {"type": "string", "description": "可选：进程名关键字，如 WeChat / EXCEL"},
                        },
                        "required": ["title_pattern"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "desktop_ocr_click",
                    "description": "当 UIA 控件树识别不到目标按钮（如自绘界面/微信/画布）时，通过本地 OCR 找字点击屏幕可见文字",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "text": {"type": "string", "description": "要查找并点击的屏幕文字"},
                            "exact": {"type": "boolean", "description": "是否精确匹配，默认 false"},
                        },
                        "required": ["text"],
                    },
                },
            },
        ])
        if include_uia:
            tools.extend([
                {
                    "type": "function",
                    "function": {
                        "name": "desktop_uia_click",
                        "description": "优先按结构化 UIA 控件编号 element_id 点击桌面控件（支持后台静默触发，比盲猜像素坐标更精准）",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "element_id": {"type": "integer", "description": "UIA 控件编号"},
                                "reason": {"type": "string", "description": "点击原因"},
                            },
                            "required": ["element_id"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "desktop_uia_type",
                        "description": "向指定编号 element_id 的桌面 UIA 输入框写入文本",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "element_id": {"type": "integer", "description": "UIA 输入框编号"},
                                "text": {"type": "string", "description": "写入的文本"},
                                "press_enter": {"type": "boolean", "description": "输入后是否回车，默认 false"},
                            },
                            "required": ["element_id", "text"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "desktop_scroll",
                        "description": "在目标桌面窗口后台滚动翻页（不移动用户鼠标、不抢键盘焦点）",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "direction": {"type": "string", "enum": ["down", "up"]},
                                "clicks": {"type": "integer", "description": "滚轮刻度（1~12，默认 4）"},
                            },
                            "required": ["direction"],
                        },
                    },
                },
            ])

    if allow_vision_escalation:
        tools.append({
            "type": "function",
            "function": {
                "name": "request_screenshot",
                "description": "仅当当前结构化控件/DOM 列表无法确定目标位置时，申请补拍一张当前画面截图",
                "parameters": {
                    "type": "object",
                    "properties": {"reason": {"type": "string"}},
                },
            },
        })

    tools.append({
        "type": "function",
        "function": {
            "name": "wait_ms",
            "description": "短暂等待页面加载或动画完成（100~10000 毫秒）",
            "parameters": {
                "type": "object",
                "properties": {"ms": {"type": "integer"}},
                "required": ["ms"],
            },
        },
    })

    if allow_pool:
        tools.extend([
            {
                "type": "function",
                "function": {
                    "name": "pool_list",
                    "description": "查看系统中所有多维数据池的名称、模式、剩余可用行数及字段键名（field_key）",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "pool_find",
                    "description": "在多维表格中查询某字段是否已存在记录（常用于私信前判重）",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "table_name": {"type": "string", "description": "多维表名称"},
                            "field_key": {"type": "string", "description": "字段键名"},
                            "value": {"type": "string", "description": "匹配值"},
                        },
                        "required": ["table_name", "field_key", "value"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "pool_pop",
                    "description": "从多维数据池领取下一条可用记录",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "table_name": {"type": "string", "description": "多维表名称"},
                        },
                        "required": ["table_name"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "pool_push",
                    "description": "向多维表格追加一条结构化记录（如已触达用户台账）",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "table_name": {"type": "string", "description": "多维表名称"},
                            "row": {"type": "object", "description": "行字段对象"},
                        },
                        "required": ["table_name", "row"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "pool_update",
                    "description": "更新多维表格指定行的字段值或消费状态（available/consumed）",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "table_name": {"type": "string", "description": "多维表名称"},
                            "row_id": {"type": "string", "description": "记录行 ID"},
                            "cells": {"type": "object", "description": "要更新的字段键值对"},
                            "status": {"type": "string", "enum": ["available", "consumed"]},
                        },
                        "required": ["table_name", "row_id"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "set_var",
                    "description": "将提取到的结果写入当前工作流变量供后续步骤使用",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "key": {"type": "string"},
                            "value": {"type": "string"},
                        },
                        "required": ["key", "value"],
                    },
                },
            },
        ])

    if allow_human:
        tools.append({
            "type": "function",
            "function": {
                "name": "ask_human",
                "description": "遇到登录扫码、验证码、人机校验或需人工判断时，暂停并通知手机/桌面人工接管处理",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string", "description": "简短标题"},
                        "prompt": {"type": "string", "description": "给操作者的说明"},
                    },
                    "required": ["title", "prompt"],
                },
            },
        })

    tools.append({
        "type": "function",
        "function": {
            "name": "finish",
            "description": "当目标已达成（或确定无法达成）时立即调用此工具结束本节点",
            "parameters": {
                "type": "object",
                "properties": {
                    "success": {"type": "boolean", "description": "是否成功达成目标"},
                    "summary": {"type": "string", "description": "结果简述"},
                    "data": {"type": "object", "description": "可选：提取到的结构化数据"},
                },
                "required": ["success", "summary"],
            },
        },
    })
    return tools


class RejectedAction(ValueError):
    """The proposal was refused before dispatch, so re-observation is safe."""


_JSON_TYPES = {"string": str, "integer": int, "boolean": bool, "object": dict}


class AgentActions:
    def __init__(
        self,
        ctx: Any,
        *,
        is_web: bool,
        allow_human: bool,
        allow_pool: bool,
        reserve_web_action: Callable[[], None] | None,
        log: Callable[[str, str], None],
        include_uia: bool = False,
        silent_desktop: bool = False,
        allow_vision_escalation: bool = False,
        safety_gate: Callable[[ContractAssessment], tuple[bool, str]] | None = None,
        ghost_cursor_cb: Callable[[int, int, str], None] | None = None,
    ):
        self.ctx = ctx
        self.is_web = is_web
        self.silent_desktop = silent_desktop
        self.reserve = reserve_web_action
        self.log = log
        self.safety_gate = safety_gate
        self.ghost_cursor_cb = ghost_cursor_cb
        self.tools = build_agent_tools(
            is_web=is_web,
            allow_human=allow_human,
            allow_pool=allow_pool,
            include_uia=include_uia,
            allow_vision_escalation=allow_vision_escalation,
        )
        self.schemas = {t["function"]["name"]: t["function"]["parameters"] for t in self.tools}
        self._last_input: tuple | None = None
        self._written: list[dict] = []

    @property
    def has_effects(self) -> bool:
        return bool(self._last_input or self._written)

    def validate(self, name: str, args: dict[str, Any]) -> None:
        schema = self.schemas.get(name)
        if not schema or not isinstance(args, dict):
            raise RejectedAction("动作不在当前节点的授权范围内，或参数格式无效")
        if not all(k in args for k in schema.get("required", [])):
            raise RejectedAction("工具缺少必填参数")
        for k, v in args.items():
            spec = schema["properties"].get(k)
            if not spec or type(v) is not _JSON_TYPES[spec["type"]] or ("enum" in spec and v not in spec["enum"]):
                raise RejectedAction(f"无效工具参数 {k}")
        if name == "web_goto":
            try:
                url = urlsplit(args["url"].strip())
                if url.scheme not in ("https", "http") or not url.hostname or url.username is not None:
                    raise ValueError
            except ValueError:
                raise RejectedAction("仅支持不带登录信息的 HTTP/HTTPS 地址") from None

    def dispatch(self, name: str, args: dict[str, Any], frame: dict[str, Any]) -> dict[str, Any]:
        self.validate(name, args)
        ctx = self.ctx
        ctx._stop_checker()
        if name == "pool_push" and args in self._written:
            raise RejectedAction("当前节点已经写入过相同行，请核对结果")
        effect = None
        if name in (
            "web_click", "web_click_selector", "web_input", "web_press_key",
            "desktop_click", "desktop_type", "desktop_hotkey", "desktop_ocr_click",
            "desktop_uia_click", "desktop_uia_type",
        ):
            effect = (frame["signature"], name, {k: v for k, v in args.items() if k != "reason"})
            if effect == self._last_input:
                raise RejectedAction("界面未变化，不重复提交相同操作，请核对结果")
        if name.startswith("web_") and name != "web_list_tabs":
            if self.reserve and name != "web_extract":
                self.reserve()
            page = ctx.web._ensure_page()
            if page is not frame["page"] or page.url != frame["url"]:
                raise RejectedAction("网页已切换，请重新观察")
            if name in ("web_input", "web_click"):
                eid = args["element_id"]
                el = next((e for e in frame["elements"] if e["id"] == eid), None)
                if not el or el.get("disabled") or el.get("type") == "password":
                    raise RejectedAction("目标不存在、不可操作或为密码框")
                if page.evaluate(_SAME_ELEMENT, el) is not True:
                    raise RejectedAction("页面控件已变化，请重新观察")
            if name == "web_click_selector":
                raw_sel = str(args.get("selector") or "").strip()
                if not raw_sel or "password" in raw_sel.lower():
                    raise RejectedAction("选择器无效或不允许操作密码框")
            if name == "web_press_key":
                focused = next((el for el in frame["elements"] if el.get("focused")), None)
                if focused and (focused.get("type") == "password" or page.evaluate(_SAME_ELEMENT, focused) is not True):
                    raise RejectedAction("按键目标已变化或为密码框")
            ctx._stop_checker()
        elif name == "desktop_click":
            if not (0 <= args["x"] < int(frame["orig_width"] * frame["scale"])
                    and 0 <= args["y"] < int(frame["orig_height"] * frame["scale"])
                    and 1 <= args.get("clicks", 1) <= 3):
                raise RejectedAction("点击超出当前截图或点击次数无效")
        elif name in ("desktop_uia_click", "desktop_uia_type"):
            eid = args["element_id"]
            el = next((e for e in (frame.get("elements") or []) if e.get("id") == eid), None)
            if not el:
                raise RejectedAction("桌面控件编号不存在，请重新观察")
            if el.get("is_password") and self.safety_gate is None:
                raise RejectedAction("目标为密码框，禁止自动填写")

        contract = evaluate_action_contract(name, args, frame)
        if contract.requires_confirmation and self.safety_gate is not None:
            self.log(f"🛡️ 关键操作等待确认：{contract.summary}", "warn")
            approved, resolved_by = self.safety_gate(contract)
            if not approved:
                if resolved_by in ("double_esc", "f12", "emergency_stop"):
                    raise StopRequestedError("已紧急叫停当前操作")
                raise StopRequestedError(f"用户已拦截敏感操作：{contract.summary}")
        if self.ghost_cursor_cb is not None and contract.requires.target_point is not None:
            gx, gy = contract.requires.target_point
            self.ghost_cursor_cb(gx, gy, contract.summary)

        if effect:
            self._last_input = effect

        if name == "request_screenshot":
            return {"ok": True, "_escalate_vision": True, "reason": str(args.get("reason") or "")}

        if name == "finish":
            return {
                "_finish": True,
                "success": bool(args.get("success", False)),
                "summary": str(args.get("summary") or ""),
                "data": args.get("data") if isinstance(args.get("data"), dict) else {},
            }

        if name == "wait_ms":
            ms = max(100, min(10000, int(args.get("ms") or 1000)))
            ctx.sleep(ms / 1000.0)
            return {"ok": True, "waited_ms": ms}

        if name == "ask_human":
            title = str(args.get("title") or "AI 需要人工协助")
            prompt = str(args.get("prompt") or "请处理当前页面阻塞（如登录/验证码）后继续")
            self.log(f"🙋 AI 请求人工协助：{title}", "warn")
            res = ctx.approval.request(
                title=title,
                prompt=prompt,
                approval_type="remote_takeover",
                capture_mode="full_screen",
                timeout_sec=300,
            )
            if not res.get("approved"):
                raise StopRequestedError("人工协助已拒绝或取消")
            return {"ok": True, "human_result": res}

        if name == "pool_list":
            pools = db.list_pools()
            return {
                "ok": True,
                "tables": [
                    {
                        "name": p["name"],
                        "mode": p.get("mode", "consume_once"),
                        "available": p.get("available_count", 0),
                        "total": p.get("total_count", 0),
                        "fields": [f.get("field_key") or f.get("name") for f in (p.get("fields") or [])[:15]],
                    }
                    for p in pools[:25]
                ],
            }

        if name == "pool_find":
            tname = str(args.get("table_name") or "").strip()
            fkey = str(args.get("field_key") or "").strip()
            val = args.get("value", "")
            matches = db.find_pool_rows(tname, field_ident=fkey, value=val, limit=1)
            return {"ok": True, "found": bool(matches), "row": matches[0] if matches else None}

        if name == "pool_pop":
            tname = str(args.get("table_name") or "").strip()
            item = db.pop_pool_item(tname, run_id=getattr(ctx, "run_id", "") or "agent")
            if item is None:
                return {"ok": True, "empty": True, "row": None}
            return {"ok": True, "empty": False, "row_id": item["id"], "value": item["value"], "remaining": item.get("remaining", 0)}

        if name == "pool_push":
            tname = str(args.get("table_name") or "").strip()
            row = args.get("row")
            if not tname or not isinstance(row, dict):
                return {"ok": False, "error": "table_name 与 row(对象) 必填"}
            res = db.push_pool_items(tname, [row], summary=True)
            self._written.append(args)
            return {"ok": True, "added": res["added"], "table": res["pool"]["name"]}

        if name == "pool_update":
            tname = str(args.get("table_name") or "").strip()
            rid = str(args.get("row_id") or "").strip()
            cells = args.get("cells") if isinstance(args.get("cells"), dict) else None
            st = str(args.get("status") or "").strip() or None
            updated = db.patch_pool_row(tname, rid, cells=cells, status=st)
            if not updated:
                return {"ok": False, "error": f"未找到数据行 {rid}"}
            return {"ok": True, "row_id": updated["id"], "status": updated["status"]}

        if name == "set_var":
            k = str(args.get("key") or "").strip()
            if not k:
                return {"ok": False, "error": "key 不能为空"}
            if hasattr(ctx, "vars") and isinstance(ctx.vars, dict):
                ctx.vars[k] = args.get("value", "")
            return {"ok": True, "key": k}

        if self.is_web:
            if name == "web_click":
                eid = int(args.get("element_id"))
                el = next((e for e in (frame.get("elements") or []) if e.get("id") == eid), None) or {}
                ctx.web.click(f'[data-af-som="{eid}"]', timeout_ms=6000)
                return {
                    "ok": True,
                    "clicked_element": eid,
                    "selector": str(el.get("selector_hint") or ""),
                    "selector_candidates": list(el.get("selector_candidates") or []),
                    "element_text": str(el.get("text") or ""),
                    "element_tag": str(el.get("tag") or ""),
                    "url": str(frame.get("url") or ""),
                }
            if name == "web_input":
                eid = int(args.get("element_id"))
                el = next((e for e in (frame.get("elements") or []) if e.get("id") == eid), None) or {}
                txt = str(args.get("text") or "")
                ctx.web.input_text(
                    f'[data-af-som="{eid}"]',
                    txt,
                    input_mode="type",
                    clear_before=bool(args.get("clear_before", True)),
                    press_enter=bool(args.get("press_enter", False)),
                    timeout_ms=6000,
                )
                return {
                    "ok": True,
                    "input_element": eid,
                    "length": len(txt),
                    "selector": str(el.get("selector_hint") or ""),
                    "selector_candidates": list(el.get("selector_candidates") or []),
                    "element_text": str(el.get("text") or ""),
                    "element_placeholder": str(el.get("placeholder") or ""),
                    "element_tag": str(el.get("tag") or ""),
                    "contenteditable": bool(el.get("contenteditable")),
                    "url": str(frame.get("url") or ""),
                }
            if name == "web_scroll":
                direction = str(args.get("direction") or "down")
                amt = max(100, min(2000, int(args.get("amount") or 550)))
                delta = amt if direction == "down" else -amt
                ctx.web.scroll(delta_y=delta)
                return {"ok": True, "scrolled": delta}
            if name == "web_press_key":
                key = str(args.get("key") or "Enter")
                page = ctx.web._ensure_page()
                page.keyboard.press(key)
                return {"ok": True, "pressed": key}
            if name == "web_goto":
                url = str(args.get("url") or "").strip()
                ctx.web.goto(url)
                return {"ok": True, "url": url}
            if name == "web_back":
                page = ctx.web._ensure_page()
                page.go_back(wait_until="domcontentloaded", timeout=8000)
                return {"ok": True, "url": page.url}
            if name == "web_list_tabs":
                return {"ok": True, "tabs": ctx.web.list_tabs()}
            if name == "web_switch_tab":
                idx = args.get("index")
                match = str(args.get("match") or "")
                close_cur = bool(args.get("close_current", False))
                switched = ctx.web.switch_tab(
                    match=match,
                    index=int(idx) if idx is not None else None,
                    close_current=close_cur,
                )
                return {"ok": True, **switched}
            if name == "web_extract":
                eid = args.get("element_id")
                sel = str(args.get("selector") or "").strip()
                attr = str(args.get("attr_name") or "").strip()
                target_sel = f'[data-af-som="{int(eid)}"]' if eid is not None else sel
                if not target_sel:
                    return {"ok": False, "error": "element_id 或 selector 至少填一个"}
                val = ctx.web.extract(
                    target_sel,
                    extract_type="attr" if attr else "inner_text",
                    attr_name=attr,
                    timeout_ms=4000,
                )
                el_hint = ""
                if eid is not None:
                    el = next((e for e in (frame.get("elements") or []) if e.get("id") == int(eid)), None) or {}
                    el_hint = str(el.get("selector_hint") or "")
                return {"ok": True, "text": str(val or "")[:800], "selector": el_hint or sel}
            if name == "web_click_selector":
                sel = str(args.get("selector") or "").strip()
                ctx.web.click(sel, timeout_ms=6000)
                return {
                    "ok": True,
                    "selector": sel,
                    "url": str(frame.get("url") or ""),
                }
        else:
            win_meta = frame.get("window") or {}
            win_title = str(win_meta.get("title") or "")
            win_process = str(win_meta.get("process") or "")
            if name == "desktop_click":
                scale = float(frame.get("scale") or 1.0)
                off_x = int(frame.get("offset_x") or 0)
                off_y = int(frame.get("offset_y") or 0)
                abs_x = int(round(float(args.get("x", 0)) / scale)) + off_x
                abs_y = int(round(float(args.get("y", 0)) / scale)) + off_y
                if "click_reference" in frame and not click_patch_unchanged(frame, abs_x, abs_y):
                    raise RejectedAction("目标区域已变化，已取消点击，请重新观察")
                ctx._stop_checker()
                btn = str(args.get("button") or "left")
                win_hwnd = int(win_meta.get("hwnd") or 0)
                if self.silent_desktop and win_hwnd:
                    if get_sensory_motor().background_click(win_hwnd, abs_x, abs_y, right_button=(btn == "right")):
                        return {
                            "ok": True, "x": abs_x, "y": abs_y, "silent": True,
                            "window_title": win_title, "window_process": win_process,
                        }
                ctx.mouse.click(
                    abs_x,
                    abs_y,
                    button=btn,
                    clicks=int(args.get("clicks") or 1),
                )
                return {
                    "ok": True, "x": abs_x, "y": abs_y, "silent": False,
                    "window_title": win_title, "window_process": win_process,
                }
            if name == "desktop_scroll":
                direction = str(args.get("direction") or "down")
                clicks = max(1, min(12, int(args.get("clicks") or 4)))
                signed = -clicks if direction == "down" else clicks
                win_hwnd = int(win_meta.get("hwnd") or 0)
                if win_hwnd and get_sensory_motor().background_scroll(win_hwnd, delta_clicks=signed):
                    return {
                        "ok": True, "scrolled_clicks": signed, "silent": True,
                        "window_title": win_title, "window_process": win_process,
                    }
                return {"ok": False, "error": "未找到可后台滚动的目标窗口"}
            if name == "desktop_type":
                txt = str(args.get("text") or "")
                ctx.input.type(txt, press_enter=bool(args.get("press_enter", False)))
                return {"ok": True, "length": len(txt), "window_title": win_title, "window_process": win_process}
            if name == "desktop_hotkey":
                keys = str(args.get("keys") or "")
                ctx.keyboard.hotkey(keys)
                return {"ok": True, "keys": keys, "window_title": win_title, "window_process": win_process}
            if name == "desktop_list_windows":
                from app.core.window_engine import list_windows
                wins = [
                    {"title": w.get("title", "")[:80], "process": w.get("process", ""), "foreground": bool(w.get("foreground"))}
                    for w in list_windows(include_empty_title=False)[:20]
                ]
                return {"ok": True, "windows": wins}
            if name == "desktop_activate_window":
                from app.core.window_engine import activate_window
                tp = str(args.get("title_pattern") or "").strip()
                pp = str(args.get("process_pattern") or "").strip()
                w = activate_window(title_pattern=tp, process_pattern=pp, timeout_sec=4.0)
                return {"ok": True, "window_title": w.get("title", ""), "window_process": w.get("process", "")}
            if name == "desktop_ocr_click":
                q = str(args.get("text") or "").strip()
                exact = bool(args.get("exact", False))
                hit = ctx.ocr.click_text(q, timeout=5.0, window_title=win_title, exact=exact)
                return {"ok": True, "query": q, "x": hit.get("x"), "y": hit.get("y"), "window_title": win_title, "window_process": win_process}
            if name == "desktop_uia_click":
                eid = int(args.get("element_id"))
                el = next(e for e in (frame.get("elements") or []) if e.get("id") == eid)
                info = get_sensory_motor().click_control(
                    silent=self.silent_desktop,
                    window_title=win_title,
                    control_name=el.get("name") or "",
                    automation_id=el.get("automation_id") or "",
                    control_type=el.get("control_type") or "",
                    use_invoke=True,
                )
                return {
                    "ok": True,
                    "element_id": eid,
                    "silent": bool(info.get("silent")),
                    "name": el.get("name") or "",
                    "control_name": el.get("name") or "",
                    "automation_id": el.get("automation_id") or "",
                    "control_type": el.get("control_type") or "",
                    "window_title": win_title,
                    "window_process": win_process,
                }
            if name == "desktop_uia_type":
                eid = int(args.get("element_id"))
                txt = str(args.get("text") or "")
                el = next(e for e in (frame.get("elements") or []) if e.get("id") == eid)
                info = get_sensory_motor().set_control_text(
                    txt,
                    silent=self.silent_desktop,
                    window_title=win_title,
                    control_name=el.get("name") or "",
                    automation_id=el.get("automation_id") or "",
                    control_type=el.get("control_type") or "",
                    press_enter=bool(args.get("press_enter", False)),
                )
                return {
                    "ok": True,
                    "element_id": eid,
                    "silent": bool(info.get("silent")),
                    "length": len(txt),
                    "control_name": el.get("name") or "",
                    "automation_id": el.get("automation_id") or "",
                    "control_type": el.get("control_type") or "",
                    "window_title": win_title,
                    "window_process": win_process,
                }

        return {"ok": False, "error": f"不支持的动作: {name}"}


# A tool id belongs to one observation. Check the marked node again after
# inference and after waiting for the workflow's web action slot.
_SAME_ELEMENT = r"""
expected => {
    const nodes = document.querySelectorAll('[data-af-som="' + expected.id + '"]');
    if (nodes.length !== 1) return false;
    const el = nodes[0];
    const editable = el.matches('input,textarea') || el.isContentEditable;
    const text = editable ? '' : (el.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 60);
    return el.tagName.toLowerCase() === expected.tag && !el.matches(':disabled,[aria-disabled="true"]')
        && (el.getAttribute('role') || '') === (expected.role || '')
        && (el.getAttribute('type') || '').toLowerCase() === (expected.type || '')
        && (el.getAttribute('placeholder') || '') === (expected.placeholder || '')
        && (text || el.getAttribute('aria-label') || '') === (expected.text || '');
}
"""
