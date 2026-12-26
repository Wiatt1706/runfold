from __future__ import annotations
from pathlib import Path
import ast
import re
from typing import Any

from app.config import TEMPLATES_DIR
from app.core.input_engine import is_running_as_admin
from app.core.runner import classify_workflow_concurrency
from app.core.window_engine import find_window
from app.core.workflow_contract import parse_args, resolve_inputs
from app.database import db
from app.models import Workflow, WorkflowCreate, WorkflowStep

_TPL_RE = re.compile(r"\{\{\s*([^\{\}]+?)\s*\}\}")


def _extract_refs(obj: Any) -> list[str]:
    refs: list[str] = []
    if isinstance(obj, str):
        refs.extend(_TPL_RE.findall(obj))
    elif isinstance(obj, dict):
        for v in obj.values():
            refs.extend(_extract_refs(v))
    elif isinstance(obj, list):
        for v in obj:
            refs.extend(_extract_refs(v))
    return refs


def diagnose_workflow(
    wf: Workflow | WorkflowCreate,
    workflow_id: str = "",
    *,
    db_override: Any = None,
) -> dict[str, Any]:
    """
    JetBrains IDEA-style Pre-Flight Static Analyzer for AutoForge workflows.
    Detects broken selectors, missing templates/pools/secrets, Python syntax errors,
    and classifies concurrency lane (exclusive_desktop vs parallel_background).
    """
    issues: list[dict[str, Any]] = []

    def add(severity: str, code: str, message: str, suggestion: str = "", step_id: str = "", step_name: str = ""):
        issues.append(
            {
                "severity": severity,  # error | warning | info
                "code": code,
                "step_id": step_id,
                "step_name": step_name,
                "message": message,
                "suggestion": suggestion,
            }
        )

    store = db_override or db
    global_vars, secrets_map = store.get_all_vars_and_secrets()
    pools_by_name = {key: p for p in store.list_pools() for key in (p["name"], p.get("id")) if key}
    wf_ids = {w.id for w in store.list_workflows()}
    cfg = store.get_global_config()

    defined_vars: set[str] = set(global_vars.keys()) | set((wf.variables or {}).keys()) | {"loop_index"}

    # Classify execution lane
    temp_wf = (
        wf
        if isinstance(wf, Workflow)
        else Workflow(
            id=workflow_id or "draft",
            webhook_token="",
            created_at="",
            updated_at="",
            **wf.model_dump(),
        )
    )
    lane = classify_workflow_concurrency(temp_wf)

    steps_to_check = list(wf.steps or [])
    if not steps_to_check and (wf.script_code or "").strip():
        code = (wf.script_code or "").strip()
        try:
            ast.parse(code)
            from app.core.code_sync import python_to_steps
            ok, parsed_steps, _, _ = python_to_steps(code, [])
            if ok and parsed_steps:
                steps_to_check = parsed_steps
        except SyntaxError as e:
            add(
                "error",
                "PY_SYNTAX",
                f"Python 语法错误（第 {e.lineno} 行）：{e.msg}",
                "请检查缩进、引号或括号配对后再运行",
            )
    if True:
        enabled_steps = [s for s in steps_to_check if s.enabled]
        if not enabled_steps and not issues:
            add("warning", "EMPTY_STEPS", "流程中没有已启用的步骤", "点击「开始录制」捕获操作，或在步骤流 / 代码视图中编写步骤")

        def walk(steps: list[WorkflowStep], page_ready=False, has_pool_pop=False):
            previous = None
            for s in steps:
                if not s.enabled:
                    continue
                p = s.params or {}
                t = s.type

                # 1. Variable & secret reference linting
                for ref in _extract_refs(p):
                    if ref.startswith("secret."):
                        skey = ref[7:]
                        if skey not in secrets_map:
                            add(
                                "warning",
                                "MISSING_SECRET",
                                f"引用了未配置的加密凭据 {{{{{ref}}}}}",
                                f"请前往「系统设置 → 变量与凭据」添加加密键 {skey}",
                                s.id,
                                s.name,
                            )
                    elif ref.startswith("env."):
                        pass
                    else:
                        root = ref.split(".")[0]
                        if root == "pool_item" and not has_pool_pop and root not in defined_vars:
                            add(
                                "warning",
                                "UNPOPPED_POOL_REF",
                                f"引用了 {{{{{ref}}}}}，但前置步骤中未找到「数据池取下一条」",
                                "请在此步之前插入一个 pool_pop 步骤取出数据",
                                s.id,
                                s.name,
                            )

                # 2. Action-specific checks
                if t in ("web_connect", "web_goto"):
                    if p.get("window_state", "keep") not in ("keep", "normal", "maximized", "fullscreen"):
                        add("error", "WINDOW_STATE", "窗口模式无效", "重新选择浏览器窗口模式", s.id, s.name)
                    if t == "web_connect":
                        page_ready = p.get("mode", wf.settings.browser_mode) == "cdp"
                    else:
                        page_ready = True
                if t == "web_switch_tab":
                    page_ready = True
                if t == "file_search":
                    if not str(p.get("directory") or "").strip() or not str(p.get("pattern") or "").strip():
                        add("error", "FILE_SEARCH_MISSING", "文件检索缺少目录或文件名", "填写检索目录和文件名", s.id, s.name)
                    if p.get("mode") == "all" and p.get("open_result"):
                        add("error", "FILE_SEARCH_OPEN_ALL", "不能一次打开全部结果", "选择唯一匹配或最新文件", s.id, s.name)
                elif t == "file_ops":
                    fop = str(p.get("op") or "read_text").strip().lower()
                    fpath = str(p.get("path") or "").strip()
                    if not fpath:
                        add("error", "FILE_OPS_MISSING_PATH", "文件操作缺少源路径", "请填写文件或目录路径", s.id, s.name)
                    elif fop == "delete" and "{{" not in fpath:
                        try:
                            rp = Path(fpath).resolve()
                            if rp == rp.parent or rp == Path.home().resolve():
                                add("error", "FILE_OPS_DANGEROUS_DELETE", "禁止删除盘符根目录或用户主目录", "请指定具体的子目录或文件路径", s.id, s.name)
                        except Exception:
                            pass
                    if fop in ("copy", "move", "zip", "unzip") and not str(p.get("target_path") or "").strip():
                        add("error", "FILE_OPS_MISSING_TARGET", f"文件操作「{fop}」缺少目标路径", "请填写目标路径", s.id, s.name)
                elif t == "window_control":
                    wact = str(p.get("action") or "file_dialog").strip().lower()
                    if wact == "file_dialog" and not str(p.get("file_path") or "").strip():
                        add("error", "FILE_DIALOG_MISSING_PATH", "系统文件对话框缺少要填入的文件路径", "请填写本地文件完整路径或 {{变量}}", s.id, s.name)
                    elif wact != "file_dialog" and not str(p.get("title_pattern") or "").strip() and not str(p.get("process_pattern") or "").strip():
                        add("error", "WIN_CTRL_MISSING_TARGET", "窗口控制未指定窗口标题或进程名", "请填写窗口标题正则或进程名", s.id, s.name)
                elif t == "clipboard_set":
                    if str(p.get("content_type") or "text").lower() in ("files", "image") and not str(p.get("text") or "").strip():
                        add("error", "CLIPBOARD_MISSING_PATH", "富剪贴板模式未填写本地路径", "请填写图片或文件路径（支持多行）", s.id, s.name)
                elif t == "switch_case":
                    if not str(p.get("value") or "").strip():
                        add("warning", "SWITCH_EMPTY_VALUE", "多路条件分支未填写待匹配的值或 {{变量}}", "请填写要判断的值，如 {{status}}", s.id, s.name)
                    enabled_cases = [c for c in s.children if c.enabled]
                    if not enabled_cases:
                        add("warning", "SWITCH_EMPTY_CASES", "多路条件分支没有已启用的 Case 分支", "请向多路分支内添加子步骤或步骤组并填写匹配值", s.id, s.name)
                elif t == "try_catch":
                    if not any(child.enabled for child in s.children):
                        add("warning", "EMPTY_TRY_BRANCH", "异常捕获块 (Try) 内没有已启用的步骤", "请向 Try 分支添加要保护的步骤", s.id, s.name)
                elif t == "wait_any":
                    enabled_races = [c for c in s.children if c.enabled]
                    if not enabled_races:
                        add("error", "EMPTY_WAIT_ANY", "多画面竞态等待没有可用候选分支", "请添加至少一个带探测目标的子步骤或条件分支", s.id, s.name)
                    else:
                        probeable_types = {"condition_if", "ocr_click", "image_click", "image_wait", "window_activate", "window_wait"}
                        for rc in enabled_races:
                            tgt_rc = next((c for c in (rc.children or []) if c.enabled), rc) if rc.type == "step_group" else rc
                            is_ok = (
                                tgt_rc.type in probeable_types
                                or tgt_rc.type.startswith("web_")
                                or tgt_rc.type.startswith("uia_")
                            )
                            if not is_ok:
                                add("warning", "WAIT_ANY_UNPROBEABLE", f"竞态候选「{rc.name}」不含可探测目标", "建议改用条件分支、网页元素、UIA 控件、OCR/找图或窗口操作", s.id, s.name)
                elif t == "random_choice":
                    count = sum(child.enabled for child in s.children)
                    if not count:
                        add("error", "EMPTY_CHOICE", "没有可选入口", "添加至少一个已启用的动作或步骤组", s.id, s.name)
                    elif count == 1:
                        add("warning", "ONE_CHOICE", "只有一个可用入口", "添加第二个候选后才能随机切换", s.id, s.name)
                elif t == "web_goto":
                    url = str(p.get("url") or "").strip()
                    if not url or url in ("http://", "https://"):
                        add("error", "EMPTY_URL", "网页跳转 URL 未填写", "请输入完整网址或 {{变量}}", s.id, s.name)
                elif t == "http_request":
                    url = str(p.get("url") or "").strip()
                    if not url or url in ("http://", "https://"):
                        add("error", "EMPTY_HTTP_URL", "HTTP 请求地址未填写", "请输入完整的接口 URL 或 {{变量}}", s.id, s.name)
                elif t in ("web_click", "web_input", "web_extract", "web_select", "web_upload_file"):
                    needs_sel = not (t == "web_extract" and str(p.get("extract_type") or "") in ("page_url", "page_path"))
                    if needs_sel and not str(p.get("selector") or "").strip():
                        add("error", "EMPTY_SELECTOR", "缺少网页元素选择器", "点击「拾取元素」选择目标", s.id, s.name)
                    if t == "web_upload_file" and not str(p.get("file_path") or "").strip():
                        add("error", "EMPTY_UPLOAD_FILE", "上传文件未填写文件路径", "填写本机文件路径（每行一个）", s.id, s.name)
                    if not page_ready:
                        add("info", "CHECK_WEB_TARGET", "此操作依赖已打开的页面",
                            "若运行时没有目标标签页，请先添加「打开网址」", s.id, s.name)
                        page_ready = True
                    if (previous and previous.type == "web_wait" and p.get("selector")
                            and previous.params.get("selector") == p["selector"]
                            and previous.params.get("state") in ("hidden", "detached")):
                        add("warning", "HIDDEN_WEB_TARGET", "上一步等待此元素消失",
                            "如需立即操作，请改为等待可见或更换目标", s.id, s.name)
                elif t == "web_download":
                    if not str(p.get("selector") or "").strip() and not str(p.get("url") or "").strip():
                        add("error", "EMPTY_DOWNLOAD_TARGET", "网页下载缺少目标", "填写下载按钮选择器或直链 URL", s.id, s.name)
                    if not page_ready:
                        add("info", "CHECK_WEB_TARGET", "此操作依赖已打开的页面",
                            "若运行时没有目标标签页，请先添加「打开网址」", s.id, s.name)
                        page_ready = True
                elif t in ("image_click", "image_wait"):
                    tpl = str(p.get("template") or "").strip()
                    if not tpl:
                        add("error", "EMPTY_TEMPLATE", "未选择找图模板图像", "点击右侧「框选屏幕区域保存为找图模板」", s.id, s.name)
                    elif not (TEMPLATES_DIR / tpl).is_file():
                        add("error", "MISSING_TEMPLATE_FILE", f"模板文件不存在：{tpl}", "请重新框选截取该图像模板", s.id, s.name)
                elif t == "ocr_click":
                    if not str(p.get("query") or "").strip():
                        add("error", "EMPTY_OCR_QUERY", "未填写要查找点击的屏幕文字", "输入按钮文字或关键字", s.id, s.name)
                elif t in ("pool_pop", "pool_push") or (t == "loop" and p.get("loop_mode") == "data_pool"):
                    pname = str(p.get("pool_name") or "").strip()
                    if not pname:
                        add("error", "EMPTY_POOL", "未选择目标配置数据池", "在下拉框中选择数据池", s.id, s.name)
                    elif pname not in pools_by_name:
                        add("error", "MISSING_POOL", f"数据池「{pname}」不存在", "请先在「资源与工具 → 数据池」中创建该数据池", s.id, s.name)
                    elif t != "pool_push":
                        if t == "pool_pop":
                            has_pool_pop = True
                        pl = pools_by_name[pname]
                        if t == "loop" and p.get("reliable_consume") is True:
                            if pl["mode"] != "consume_once":
                                add("error", "RELIABLE_POOL_MODE", "可靠消费仅支持一次消费表", "选择一次消费表或关闭可靠消费", s.id, s.name)
                            if not any(child.enabled for child in s.children):
                                add("error", "EMPTY_RELIABLE_LOOP", "可靠消费循环缺少启用的子步骤", "请添加处理当前行的步骤", s.id, s.name)
                        if pl["mode"] == "consume_once" and pl["available_count"] == 0:
                            add(
                                "warning",
                                "EMPTY_POOL_ITEMS",
                                f"消费型数据池「{pname}」当前剩余 0 条可用数据",
                                "运行前请在电脑端或手机端向该数据池补充新条目",
                                s.id,
                                s.name,
                            )
                elif t == "human_approval":
                    cm = p.get("capture_mode", "full_screen")
                    if cm == "region" and not p.get("region"):
                        add("warning", "EMPTY_APPROVAL_REGION", "截图模式为「框选区域」但尚未框选范围", "点击右侧「框选发给手机的屏幕区域」", s.id, s.name)
                    elif cm == "web_selector" and not str(p.get("web_selector") or "").strip():
                        add("error", "EMPTY_APPROVAL_WEB_SEL", "截图模式为「网页元素」但未填写选择器", "请拾取网页元素选择器或改用屏幕框选区域", s.id, s.name)
                    if p.get("approval_type") == "text_input" and p.get("auto_type_desktop") and (p.get("target_x") is None or p.get("target_y") is None):
                        add(
                            "info",
                            "UNPINNED_APPROVAL_TARGET",
                            "已开启桌面反写，但未固定目标输入框坐标",
                            "若为复合多段输入框，建议在右侧「拾取目标输入框位置」防止焦点偏移",
                            s.id,
                            s.name,
                        )
                elif t == "python_script":
                    sc = str(p.get("code") or "")
                    try:
                        ast.parse(sc)
                    except SyntaxError as e:
                        add("error", "STEP_PY_SYNTAX", f"内嵌 Python 语法错误（第 {e.lineno} 行）：{e.msg}", "请检查代码语法", s.id, s.name)
                elif t == "loop_list":
                    sm = str(p.get("source_mode") or "web_cards")
                    if sm == "web_cards" and not str(p.get("selector") or "").strip():
                        add("error", "EMPTY_LIST_SELECTOR", "遍历网页卡片未设置同类元素选择器", "点击右侧「点2张自动识别」或切换为「桌面控件列表 / 找字 / 找图」模式", s.id, s.name)
                    elif sm == "uia_items" and not str(p.get("window_title") or "").strip():
                        add("info", "UNBOUND_UIA_WINDOW", "桌面控件列表未指定固定窗口，将自动继承前序激活窗口", "建议在右侧选择目标桌面应用窗口以确保更稳定", s.id, s.name)
                    elif sm == "ocr_items" and not str(p.get("query") or "").strip():
                        add("error", "EMPTY_LIST_OCR", "屏幕找字遍历未填写卡片入口文字", "填写卡片按钮文字（如「立即沟通」）", s.id, s.name)
                    elif sm == "image_items":
                        tpl = str(p.get("template") or "").strip()
                        if not tpl:
                            add("error", "EMPTY_LIST_TEMPLATE", "屏幕找图遍历未框选卡片图标模板", "点击右侧框选每张卡片重复出现的按钮/图标", s.id, s.name)
                        elif not (TEMPLATES_DIR / tpl).is_file():
                            add("error", "MISSING_TEMPLATE_FILE", f"列表模板文件不存在：{tpl}", "请重新框选模板", s.id, s.name)
                    if not s.children:
                        add("warning", "EMPTY_LIST_BODY", "循环列表内尚未添加单张卡片操作步骤", "可在录制时切入循环体示范 1 张卡片，或在编辑器内向循环体添加步骤", s.id, s.name)
                elif t == "call_workflow":
                    sub_id = str(p.get("workflow_id") or "").strip()
                    if not sub_id:
                        add("error", "EMPTY_SUB_WF", "未指定要调用的子流程", "在右侧属性栏选择一个子流程", s.id, s.name)
                    elif workflow_id and sub_id == workflow_id:
                        add("error", "SELF_RECURSION", "子流程不能直接调用自身（会导致无限递归）", "请选择其他流程", s.id, s.name)
                    elif sub_id not in wf_ids:
                        add("error", "MISSING_SUB_WF", f"目标子流程不存在 ({sub_id})", "该子流程可能已被删除，请重新选择", s.id, s.name)
                    elif workflow_id:
                        # Detect indirect circular workflow references (A -> B -> A)
                        visited_wfs: set[str] = {workflow_id}
                        stack_check = [sub_id]
                        has_cycle = False
                        while stack_check:
                            cur_wid = stack_check.pop()
                            if cur_wid == workflow_id:
                                has_cycle = True
                                break
                            if cur_wid in visited_wfs:
                                continue
                            visited_wfs.add(cur_wid)
                            sub_obj = store.get_workflow(cur_wid)
                            if sub_obj:
                                def _collect_calls(st_list: list[WorkflowStep]) -> None:
                                    for st_item in st_list:
                                        if st_item.type == "call_workflow" and st_item.enabled:
                                            cid = str((st_item.params or {}).get("workflow_id") or "").strip()
                                            if cid:
                                                stack_check.append(cid)
                                        if st_item.children:
                                            _collect_calls(st_item.children)
                                        if st_item.else_children:
                                            _collect_calls(st_item.else_children)
                                _collect_calls(sub_obj.steps or [])
                        if has_cycle:
                            add("error", "CYCLE_SUB_WF", "检测到间接循环调用子流程（A → B → A），运行时会中止", "请移除子流程中回到当前流程的引用", s.id, s.name)

                    # 传参与子流程输入契约是否匹配
                    if sub_id and sub_id in wf_ids:
                        sub_obj = store.get_workflow(sub_id)
                        declared = list(getattr(sub_obj, "inputs", None) or []) if sub_obj else []
                        if sub_obj and declared:
                            raw_args = p.get("variables")
                            if isinstance(raw_args, str) and _TPL_RE.fullmatch(raw_args.strip()):
                                # 传参整体引用一个变量，运行期才解析，静态不做校验
                                passed, args_err = None, ""
                            else:
                                passed, args_err = parse_args(raw_args)
                            if args_err:
                                add("error", "BAD_SUB_ARGS", f"子流程「{sub_obj.name}」{args_err}", "请填写合法的 JSON 对象，形如 {\"key\": \"值\"}", s.id, s.name)
                            elif passed is not None:
                                _, in_errors, in_extras = resolve_inputs(declared, passed, static=True)
                                for err in in_errors:
                                    add(
                                        "error",
                                        "SUB_INPUT_MISMATCH",
                                        f"子流程「{sub_obj.name}」{err}",
                                        "在传参中补充该参数，或在子流程的输入契约中设置默认值 / 取消必填",
                                        s.id,
                                        s.name,
                                    )
                                if in_extras:
                                    add(
                                        "warning",
                                        "SUB_INPUT_EXTRA",
                                        f"子流程「{sub_obj.name}」未声明这些参数，运行时会被忽略：{', '.join(in_extras)}",
                                        "在子流程输入契约中补充声明，或从传参中删除",
                                        s.id,
                                        s.name,
                                    )
                        elif sub_obj:
                            add(
                                "info",
                                "SUB_NO_CONTRACT",
                                f"子流程「{sub_obj.name}」未声明输入契约，将全量继承父流程变量（隐式耦合）",
                                "建议在子流程中声明输入/输出契约，以获得参数校验与作用域隔离",
                                s.id,
                                s.name,
                            )
                elif t in ("ai_ask", "ai_vision", "ai_agent"):
                    if t == "ai_agent" and not str(p.get("goal") or "").strip():
                        add("error", "EMPTY_AI_GOAL", "AI 自主代理节点未填写目标 (goal)", "请明确描述该节点要达成的目标", s.id, s.name)
                    is_local = "127.0.0.1" in (cfg.ai_base_url or "") or "localhost" in (cfg.ai_base_url or "")
                    if not (cfg.ai_api_key or "").strip() and not is_local:
                        add(
                            "warning",
                            "MISSING_AI_KEY",
                            "尚未配置大模型 API Key",
                            "请前往「系统设置 → AI 模型」填写 OpenAI / DeepSeek / Gemini API Key 或切换至本地 Ollama",
                            s.id,
                            s.name,
                        )

                # UIPI elevation check for currently open desktop target windows
                if t in ("window_activate", "uia_click", "uia_set_text", "uia_get_text") and not is_running_as_admin():
                    wt_check = str(p.get("title_pattern") or p.get("window_title") or "").strip()
                    pp_check = str(p.get("process_pattern") or p.get("process_name") or "").strip()
                    if (wt_check or pp_check) and "{{" not in (wt_check + pp_check):
                        try:
                            open_win = find_window(title_pattern=wt_check, process_pattern=pp_check)
                            if open_win and open_win.get("elevated"):
                                add(
                                    "warning",
                                    "UIPI_ELEVATION_WARN",
                                    f"目标窗口「{open_win.get('title') or open_win.get('process')}」当前以管理员权限运行（UIPI 隔离）",
                                    "普通权限无法向管理员窗口注入键鼠，建议以管理员身份重启 Runfold",
                                    s.id,
                                    s.name,
                                )
                        except Exception:
                            pass

                # Track newly produced variables for downstream checks (including sub-workflow output contracts!)
                if t == "call_workflow":
                    sub_id_out = str(p.get("workflow_id") or "").strip()
                    if sub_id_out and sub_id_out in wf_ids:
                        sub_out_obj = store.get_workflow(sub_id_out)
                        for spec in (getattr(sub_out_obj, "outputs", None) or []):
                            ok_key = str(getattr(spec, "key", "") or "").strip()
                            if ok_key:
                                defined_vars.add(ok_key)
                for var_key_field in ("save_to", "key", "item_var", "error_var"):
                    if p.get(var_key_field):
                        defined_vars.add(str(p[var_key_field]))

                if s.children:
                    walk(s.children, page_ready, has_pool_pop)
                if s.else_children:
                    walk(s.else_children, page_ready, has_pool_pop)
                previous = s

        walk(steps_to_check)

    err_cnt = sum(1 for i in issues if i["severity"] == "error")
    warn_cnt = sum(1 for i in issues if i["severity"] == "warning")
    info_cnt = sum(1 for i in issues if i["severity"] == "info")
    score = max(0, 100 - err_cnt * 25 - warn_cnt * 8 - info_cnt * 2)

    return {
        "concurrency_lane": lane,
        "lane_label": "独占桌面键鼠（自动排队防撞车）" if lane == "exclusive_desktop" else "后台并发安全（支持多任务同时跑）",
        "ready": err_cnt == 0,
        "score": score,
        "summary": {"errors": err_cnt, "warnings": warn_cnt, "infos": info_cnt},
        "issues": issues,
    }
