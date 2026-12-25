"""Desktop/web element picking, screen preview, OCR/template matching, and list iteration inspection endpoints."""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.core.list_filter import describe_filter, normalize_filter, split_items
from app.core.overlay_tools import (
    run_crop_region_subprocess,
    run_highlight_rects_async,
    run_pick_list_subprocess,
    run_pick_point_subprocess,
)
from app.core.vision_engine import VisionEngine, capture_to_base64_jpeg
from app.core.web_engine import (
    check_cdp_status,
    inspect_web_detection_over_cdp,
    launch_browser_with_cdp,
    pick_list_items_over_cdp,
    pick_similar_web_elements_over_cdp,
    pick_web_element_over_cdp,
    verify_web_selector_over_cdp,
)
from app.core.window_engine import UIAEngine, list_windows
from app.database import db

router = APIRouter()

class CropRequest(BaseModel):
    save_as_template: bool = True
    name: str = ""
    window_title: str = ""
    hwnd: int = 0
    auto_hide_studio: bool = True


class PickTargetReq(BaseModel):
    window_title: str = ""
    hwnd: int = 0
    process_pattern: str = ""
    auto_hide_studio: bool = True


class ImageMatchTestReq(BaseModel):
    template: str
    confidence: float = 0.82
    window_title: str = ""
    grayscale: bool = False
    multi_scale: bool = False


class OCRScanReq(BaseModel):
    window_title: str = ""
    region: Optional[dict[str, int]] = None
    min_confidence: float = 0.45


class LaunchCDPReq(BaseModel):
    fullscreen: bool = False
    channel: str = "chrome"
    port: int = 9222
    use_dedicated_profile: bool = True
    start_url: str = "https://cn.bing.com"


class WebPickReq(BaseModel):
    cdp_url: str = "http://127.0.0.1:9222"
    tab_index: Optional[int] = None


class WebVerifyReq(WebPickReq):
    selector: str = ""
    parent_selector: str = ""
    parent_index: Optional[int] = None


@router.post("/pick-point")
def pick_screen_point(req: Optional[PickTargetReq] = None):
    try:
        r = req or PickTargetReq()
        return run_pick_point_subprocess(
            window_title=r.window_title,
            hwnd=r.hwnd,
            process_pattern=r.process_pattern,
            auto_hide_studio=r.auto_hide_studio,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/crop-region")
def crop_screen_region(req: CropRequest = CropRequest()):
    try:
        save_name = (req.name.strip() or "template") if req.save_as_template else ""
        if req.save_as_template and save_name == "template":
            import time
            save_name = f"tpl_{int(time.time())}"
        res = run_crop_region_subprocess(
            save_name=save_name,
            window_title=req.window_title,
            hwnd=req.hwnd,
            auto_hide_studio=req.auto_hide_studio,
        )
        if not res.get("cancelled") and req.save_as_template and res.get("filename"):
            tpl = db.create_template(
                name=req.name.strip() or res["filename"].replace(".png", ""),
                filename=res["filename"],
                width=int(res["width"]),
                height=int(res["height"]),
                source_window=res.get("source_window", ""),
            )
            res["template"] = tpl
        return res
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/windows")
def get_windows():
    return list_windows()


@router.get("/uia/tree/{hwnd}")
def inspect_uia_tree(hwnd: int, max_depth: int = 4):
    try:
        return UIAEngine().inspect_window_tree(hwnd, max_depth=min(6, max(1, max_depth)))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/screen-preview")
def screen_preview(window_title: str = ""):
    try:
        return capture_to_base64_jpeg(window_title=window_title, max_width=1440, quality=78)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/vision/match-test")
def test_image_match(req: ImageMatchTestReq):
    try:
        eng = VisionEngine()
        matches = eng.find_image(
            template=req.template,
            confidence=req.confidence,
            window_title=req.window_title,
            grayscale=req.grayscale,
            multi_scale=req.multi_scale,
            find_all=True,
        )
        return {"found": bool(matches), "matches": matches or []}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/vision/ocr-scan")
def ocr_scan(req: OCRScanReq = OCRScanReq()):
    try:
        eng = VisionEngine()
        items = eng.scan_ocr(region=req.region, window_title=req.window_title, min_confidence=req.min_confidence)
        full_text = "\n".join(str(it.get("text", "")) for it in items if it.get("text"))
        return {"count": len(items), "items": items, "full_text": full_text}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/browser/cdp-status")
def browser_cdp_status(cdp_url: str = "http://127.0.0.1:9222"):
    return check_cdp_status(cdp_url)


@router.post("/browser/launch-cdp")
def browser_launch_cdp(req: LaunchCDPReq = LaunchCDPReq()):
    try:
        return launch_browser_with_cdp(
            channel=req.channel,
            port=req.port,
            use_dedicated_profile=req.use_dedicated_profile,
            start_url=req.start_url,
            fullscreen=req.fullscreen,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/browser/pick-element")
def browser_pick_element(req: WebPickReq = WebPickReq()):
    try:
        return pick_web_element_over_cdp(cdp_url=req.cdp_url, tab_index=req.tab_index)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/browser/verify-selector")
def browser_verify_selector(req: WebVerifyReq):
    """配置期校验：该选择器能否命中、是否可见可点，并在页面上高亮回显。"""
    try:
        return verify_web_selector_over_cdp(
            cdp_url=req.cdp_url,
            tab_index=req.tab_index,
            selector=req.selector,
            parent_selector=req.parent_selector,
            parent_index=req.parent_index,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/browser/detection-report")
def browser_detection_report(req: WebPickReq = WebPickReq()):
    """配置期环境体检：列出站点实际可采集的自动化信号与风险项。"""
    try:
        return inspect_web_detection_over_cdp(cdp_url=req.cdp_url, tab_index=req.tab_index)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/browser/pick-similar")
def browser_pick_similar(req: WebPickReq = WebPickReq()):
    """2-click interactive similar-card selector capturer over CDP."""
    try:
        return pick_similar_web_elements_over_cdp(cdp_url=req.cdp_url, tab_index=req.tab_index)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


class ListPickWebReq(BaseModel):
    cdp_url: str = "http://127.0.0.1:9222"
    tab_index: Optional[int] = None
    tab_match: str = ""
    auto_hide_studio: bool = True
    mode: str = "items"  # items = 选循环项；inner = 在已保存的循环项内部选点击目标
    selector: str = ""


class ListPickDesktopReq(BaseModel):
    window_title: str = ""
    hwnd: int = 0
    process_pattern: str = ""
    auto_hide_studio: bool = True


class ListPreviewReq(BaseModel):
    source_mode: str = "ocr_items"  # web_cards | uia_items | ocr_items | image_items | grid_step
    selector: str = ""
    cdp_url: str = "http://127.0.0.1:9222"
    tab_index: Optional[int] = None
    tab_match: str = ""
    query: str = ""
    exact: bool = False
    template: str = ""
    confidence: float = 0.82
    region: Optional[dict[str, int]] = None
    window_title: str = ""
    window_hwnd: int = 0
    uia_control_type: str = "ListItemControl,DataItemControl,TreeItemControl"
    uia_control_name: str = ""
    uia_class_name: str = ""
    uia_automation_id: str = ""
    uia_container: Optional[dict[str, Any]] = None
    uia_size: Optional[dict[str, int]] = None
    start_x: int = 0
    start_y: int = 0
    step_x: int = 0
    step_y: int = 90
    count: int = 6
    filter: Optional[Any] = None
    highlight: bool = False
    highlight_ms: int = 6000


@router.get("/browser/tabs")
def browser_tabs(cdp_url: str = "http://127.0.0.1:9222"):
    """List open browser tabs so the user can pick the target window/tab before capturing list items."""
    from app.core.web_engine import WebSession

    sess = WebSession(default_mode="cdp", default_cdp_url=cdp_url)
    try:
        sess.connect(mode="cdp", cdp_url=cdp_url)
        tabs = sess.list_tabs()
        return {"ok": True, "tabs": tabs, "count": len(tabs)}
    except Exception as e:
        return {"ok": False, "tabs": [], "count": 0, "detail": f"无法连接浏览器调试端口：{e}"}
    finally:
        try:
            sess.close()
        except Exception:
            pass


@router.post("/list/pick-web")
def pick_list_web(req: ListPickWebReq):
    """
    Activate the chosen browser tab and run the single-click list picker: hovering live-highlights EVERY
    element the derived selector matches (exactly what the loop will iterate); ↑/↓ adjusts the item level.
    """
    try:
        res = pick_list_items_over_cdp(
            cdp_url=req.cdp_url,
            tab_index=req.tab_index,
            tab_match=req.tab_match,
            auto_hide_studio=req.auto_hide_studio,
            mode=req.mode,
            selector=req.selector,
        )
        return res or {"cancelled": True}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/list/pick-desktop")
def pick_list_desktop(req: ListPickDesktopReq):
    """
    Pop up the chosen desktop window and run the interactive list picker: hovering any row live-highlights
    EVERY sibling item that will be looped; ↑/↓ adjusts the item level; click confirms.
    """
    try:
        return run_pick_list_subprocess(
            window_title=req.window_title,
            hwnd=req.hwnd,
            process_pattern=req.process_pattern,
            auto_hide_studio=req.auto_hide_studio,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


def _rect_from_hit(h: dict[str, Any]) -> dict[str, int]:
    r = h.get("rect")
    if isinstance(r, dict) and r.get("width"):
        return {"left": int(r["left"]), "top": int(r["top"]), "width": int(r["width"]), "height": int(r["height"])}
    if h.get("left") is not None and h.get("width"):
        return {"left": int(h["left"]), "top": int(h["top"]), "width": int(h["width"]), "height": int(h["height"])}
    cx, cy = int(h.get("cx", 0)), int(h.get("cy", 0))
    return {"left": cx - 16, "top": cy - 10, "width": 32, "height": 20}


def _preview_desktop_hits(
    req: ListPreviewReq, mode: str, hits: list[dict[str, Any]], fspec: dict[str, Any],
) -> dict[str, Any]:
    items = []
    for index, hit in enumerate(hits):
        text = "" if mode == "image_items" else hit.get("text", "")
        item = {"index": index, "text": text, "cx": hit.get("cx"), "cy": hit.get("cy"), "rect": _rect_from_hit(hit)}
        if mode == "uia_items":
            for key in ("text", "name", "automation_id", "control_type", "class_name"):
                item[key] = hit.get(key) or ""
        items.append(item)

    passed, rejected = split_items(items, fspec)
    # The preview and highlight must agree even when two rows have identical text.
    passed_indices = {item["index"] for item in passed}
    for item in items:
        item["pass"] = item["index"] in passed_indices
    highlighted = req.highlight and bool(items)
    if highlighted:
        run_highlight_rects_async(
            rects=[{"rect": item["rect"], "pass": item["pass"]} for item in items],
            duration_ms=req.highlight_ms,
            title=req.window_title or ("桌面窗口" if mode == "uia_items" else "屏幕"),
        )

    samples = []
    for i, item in enumerate(passed[:6], 1):
        label = item["text"]
        if mode == "uia_items":
            label = (label or item["control_type"])[:36]
        elif mode == "image_items":
            label = f"卡片 #{i}"
        samples.append(f"{label} ({item['cx']},{item['cy']})")
    return {
        "ok": True,
        "count": len(items),
        "pass_count": len(passed),
        "filtered_count": len(rejected),
        "samples": samples,
        "first_xy": [passed[0]["cx"], passed[0]["cy"]] if passed else None,
        "items": items[:40],
        "highlighted": highlighted,
        "filter_desc": describe_filter(fspec),
    }


@router.post("/list/preview")
def preview_list_items(req: ListPreviewReq):
    """
    Preview the items a loop_list step would iterate — INCLUDING the configured filter — and optionally
    highlight them live (green = enters the loop, grey = filtered out).
    """
    mode = (req.source_mode or "ocr_items").strip()
    fspec = normalize_filter(req.filter)
    try:
        # ── desktop UIA ────────────────────────────────────────────────────────────────
        if mode == "uia_items":
            hits = UIAEngine().find_list_items(
                window_title=req.window_title,
                control_type=req.uia_control_type,
                control_name=req.uia_control_name,
                region=req.region,
                class_name=req.uia_class_name,
                automation_id=req.uia_automation_id,
                container=req.uia_container,
                size=req.uia_size,
            )
            return _preview_desktop_hits(req, mode, hits, fspec)

        # ── browser DOM ────────────────────────────────────────────────────────────────
        if mode == "web_cards":
            if not req.selector.strip():
                return {"ok": False, "count": 0, "items": [], "detail": "请先点击「选择元素」拾取列表项，或手动填写选择器"}
            from app.core.web_engine import WebSession

            sess = WebSession(default_mode="cdp", default_cdp_url=req.cdp_url)
            try:
                sess.connect(mode="cdp", cdp_url=req.cdp_url)
                tab = sess.resolve_target_page(tab_index=req.tab_index, tab_match=req.tab_match)
                items = sess.query_list_items(req.selector)
                passed, rejected = split_items(items, fspec)
                highlighted = False
                if req.highlight and items:
                    try:
                        sess.highlight_list_items(
                            marks=[
                                {
                                    "uid": it.get("uid", ""),
                                    "index": it.get("index", i),
                                    "selector": req.selector,
                                    "pass": it in passed,
                                }
                                for i, it in enumerate(items)
                            ],
                            duration_ms=req.highlight_ms,
                        )
                        highlighted = True
                    except Exception:
                        highlighted = False
                return {
                    "ok": True,
                    "count": len(items),
                    "pass_count": len(passed),
                    "filtered_count": len(rejected),
                    "samples": [it["text"][:48] for it in passed[:6]],
                    "first_xy": None,
                    "tab": tab,
                    "items": [
                        {
                            "index": it.get("index", i),
                            "text": it.get("text", ""),
                            "href": it.get("href", ""),
                            "id": it.get("did", ""),
                            "attrs": it.get("attrs", {}),
                            "pass": it in passed,
                        }
                        for i, it in enumerate(items[:40])
                    ],
                    "highlighted": highlighted,
                    "filter_desc": describe_filter(fspec),
                }
            finally:
                sess.close()

        eng = VisionEngine()

        # ── OCR text items ─────────────────────────────────────────────────────────────
        if mode == "ocr_items":
            if not req.query.strip():
                return {"ok": False, "count": 0, "samples": [], "detail": "请输入卡片按钮文字"}
            hits = eng.find_all_texts(
                query=req.query,
                region=req.region,
                window_title=req.window_title,
                exact=req.exact,
            )
            return _preview_desktop_hits(req, mode, hits, fspec)

        # ── image template items ───────────────────────────────────────────────────────
        if mode == "image_items":
            if not req.template.strip():
                return {"ok": False, "count": 0, "samples": [], "detail": "请先框选卡片特征按钮"}
            hits = eng.find_image(
                template=req.template,
                confidence=req.confidence,
                region=req.region,
                window_title=req.window_title,
                find_all=True,
            ) or []
            return _preview_desktop_hits(req, mode, hits, fspec)

        if mode == "grid_step":
            pts = [
                [req.start_x + req.step_x * i, req.start_y + req.step_y * i]
                for i in range(max(1, min(30, req.count)))
            ]
            return {
                "ok": True,
                "count": len(pts),
                "pass_count": len(pts),
                "filtered_count": 0,
                "samples": [f"#{i + 1} ({x},{y})" for i, (x, y) in enumerate(pts[:6])],
                "first_xy": pts[0] if pts else None,
                "items": [],
                "highlighted": False,
                "filter_desc": describe_filter(fspec),
            }

        return {"ok": False, "count": 0, "samples": [], "detail": f"未知列表模式: {mode}"}
    except Exception as e:
        return {"ok": False, "count": 0, "samples": [], "detail": str(e)}


class TwoPointListResolveReq(BaseModel):
    p1: list[int]
    p2: list[int]
    region: Optional[dict[str, int]] = None


@router.post("/list/resolve-two-points")
def resolve_two_points_list(req: TwoPointListResolveReq):
    """
    Zero-CDP Universal 2-Click Card/List Resolver (same seamless Zero-CDP trick as Extract Web Element!).
    Works on ANY regular Chrome/Edge (opened from Windows Search), Desktop app, or Remote Desktop:
    1. Reads concise button/label text at both clicked cards via UIA + tight-box OCR.
    2. If both points share the same repeating button text (e.g. '立即沟通' / '打招呼' / '查看'),
       automatically resolves to resilient `ocr_items` mode and counts all live cards on screen!
    3. Otherwise automatically resolves to `grid_step` with exact (step_x, step_y) stride!
    """
    if len(req.p1) < 2 or len(req.p2) < 2:
        return {"ok": False, "detail": "需要提供第 1 张和第 2 张卡片的点击坐标"}
    x1, y1 = int(req.p1[0]), int(req.p1[1])
    x2, y2 = int(req.p2[0]), int(req.p2[1])

    from app.core.window_engine import UIAEngine
    vis = VisionEngine()
    uia = UIAEngine()

    def _probe_label(px: int, py: int) -> str:
        # 1. Try UIA concise leaf text first
        try:
            info = uia.control_from_point(px, py) or {}
            ctype = str(info.get("control_type") or "")
            if ctype != "DocumentControl":
                cand = str(info.get("name") or info.get("value") or "").strip()
                if 1 <= len(cand) <= 18 and "\n" not in cand:
                    return cand
        except Exception:
            pass
        # 2. Tight OCR box around clicked point
        try:
            box = {"left": max(0, px - 68), "top": max(0, py - 18), "width": 136, "height": 36}
            txt = vis.read_text(region=box, clean_mode="single_line")
            if 1 <= len(txt) <= 18:
                return txt
        except Exception:
            pass
        return ""

    t1 = _probe_label(x1, y1)
    t2 = _probe_label(x2, y2)

    # Case A: Both clicked spots share the same repeating button/entry label -> resilient `ocr_items`!
    common_q = ""
    if t1 and t2:
        n1, n2 = t1.strip().lower(), t2.strip().lower()
        if n1 == n2:
            common_q = t1.strip()
        elif len(n1) >= 2 and n1 in n2:
            common_q = t1.strip()
        elif len(n2) >= 2 and n2 in n1:
            common_q = t2.strip()

    if common_q and len(common_q) <= 16:
        try:
            hits = vis.find_all_texts(query=common_q, region=req.region, exact=False)
            if len(hits) >= 2:
                return {
                    "ok": True,
                    "via": "zero_cdp_ocr",
                    "resolved_mode": "ocr_items",
                    "query": common_q,
                    "count": len(hits),
                    "first_xy": [x1, y1],
                    "samples": [f"{h['text']} ({h['cx']},{h['cy']})" for h in hits[:6]],
                    "summary": f"免 CDP 识别到 {len(hits)} 个「{common_q}」入口（自动找字遍历，滚屏/数量变化均适用）",
                }
        except Exception:
            pass

    # Case B: Cards have distinct titles (e.g. '张三' vs '李四') -> exact `grid_step` stride!
    dx = x2 - x1
    dy = y2 - y1
    est_count = 6
    if abs(dy) >= 24:
        est_count = max(3, min(15, int(680 // max(24, abs(dy)))))
    elif abs(dx) >= 40:
        est_count = max(3, min(10, int(1200 // max(40, abs(dx)))))
    samples = [s for s in (t1, t2) if s]
    return {
        "ok": True,
        "via": "zero_cdp_grid",
        "resolved_mode": "grid_step",
        "start_x": x1,
        "start_y": y1,
        "step_x": dx,
        "step_y": dy,
        "count": est_count,
        "first_xy": [x1, y1],
        "samples": samples,
        "summary": f"免 CDP 步进识别成功：首卡 ({x1},{y1}) · 间距 Δ({dx:+d},{dy:+d})px"
        + (f"（样本：{' / '.join(samples[:2])}）" if samples else ""),
    }
