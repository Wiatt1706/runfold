from __future__ import annotations
import threading
import time
from concurrent.futures import Future
from typing import TYPE_CHECKING, Any, Callable, Optional
import httpx

from app.config import APPROVALS_DIR
from app.core.vision_engine import capture_to_file
from app.database import db
from app.models import ApprovalResolveRequest

if TYPE_CHECKING:
    from app.core.takeover import TakeoverReview


class _WaitSlot:
    def __init__(self, run_id: str, review: TakeoverReview | None) -> None:
        self.run_id = run_id
        self.event = threading.Event()
        self.payload: Optional[dict[str, Any]] = None
        self.review = review
        self.check: Future[None] | None = None

    def finish_check(self) -> None:
        if self.check:
            self.check.set_result(None)
            self.check = None


class ApprovalManager:
    """Suspends live workflows awaiting remote Mobile/Desktop human intervention (captchas, 2FA, confirm, click-point)."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._slots: dict[str, _WaitSlot] = {}
        self._broadcaster: Any = None

    def set_broadcaster(self, bc: Any) -> None:
        self._broadcaster = bc

    def pending_id(self, run_id: str) -> Optional[str]:
        """Find a live prompt without granting takeover or reading historic answers."""
        with self._lock:
            return next((aid for aid, slot in self._slots.items()
                         if slot.run_id == run_id and not slot.event.is_set()), None)

    def _emit(self, evt: str, data: dict[str, Any]) -> None:
        if self._broadcaster:
            self._broadcaster.emit(evt, data)

    def notify_assistance(self, message: str) -> None:
        # No workflow data, access link, PIN, desktop screenshot or session token.
        self._send_push_notification({"title": "流程等待协助", "prompt": message}, assistance=True)

    def _send_push_notification(self, approval: dict[str, Any], override_url: str = "", *, assistance: bool = False) -> None:
        cfg = db.get_global_config()
        url = (override_url or cfg.notify_webhook_url or "").strip()
        if not url:
            return
        wtype = cfg.notify_webhook_type or "generic"
        if assistance:
            mobile_link = ""
            title = "Runfold · 流程等待协助"
            body = f"{approval['prompt']}。请打开移动工作台查看。"
        else:
            from app.core.tunnel_engine import tunnel_manager
            from app.core.relay_client import relay_client
            # Keep the pairing PIN out of third-party notification history.
            mobile_link = (relay_client.get_mobile_url() or tunnel_manager.get_best_mobile_url()[0]).split("?", 1)[0]
            title = f"Runfold 待审批：{approval['title']}"
            body = f"流程「{approval['workflow_name']}」需要你的处理：{approval.get('prompt') or approval['title']}\n客户端地址：{mobile_link}"

        def _send():
            try:
                with httpx.Client(timeout=8.0) as client:
                    if wtype == "bark":
                        client.post(url, json={"title": title, "body": body, "url": mobile_link, "group": "AutoForge"})
                    elif wtype == "feishu":
                        client.post(url, json={"msg_type": "text", "content": {"text": f"{title}\n{body}"}})
                    elif wtype == "dingtalk":
                        client.post(url, json={"msgtype": "text", "text": {"content": f"{title}\n{body}"}})
                    elif wtype == "wecom":
                        client.post(url, json={"msgtype": "text", "text": {"content": f"{title}\n{body}"}})
                    elif wtype == "ntfy":
                        client.post(url, content=body.encode("utf-8"), headers={"Title": title.encode("utf-8"), "Click": mobile_link})
                    else:
                        client.post(
                            url,
                            json={
                                "event": "assist_created" if assistance else "approval_created",
                                "title": title,
                                "body": body,
                                "mobile_url": mobile_link,
                                "approval": approval,
                            },
                        )
            except Exception:
                pass

        threading.Thread(target=_send, daemon=True).start()

    def request_approval(
        self,
        run_id: str,
        workflow_id: str,
        workflow_name: str,
        title: str,
        prompt: str = "",
        approval_type: str = "text_input",  # text_input | confirm | choice | click_point
        options: Optional[list[str]] = None,
        capture_mode: str = "full_screen",  # full_screen | window | region | web_selector | saved_image | none
        window_title: str = "",
        region: Optional[dict[str, int]] = None,
        web_selector: str = "",
        image_file: str = "",
        web_session: Any = None,
        step_id: str = "",
        step_name: str = "",
        timeout_sec: int = 300,
        notify_webhook: str = "",
        stop_checker: Optional[Callable[[], None]] = None,
        on_created: Optional[Callable[[dict[str, Any]], None]] = None,
        takeover_active: Optional[Callable[[], bool]] = None,
        review: TakeoverReview | None = None,
    ) -> dict[str, Any]:
        shot_file: Optional[str] = None
        image_meta: dict[str, Any] = {}

        if capture_mode != "none":
            fname = f"apr_{int(time.time() * 1000)}.png"
            try:
                if capture_mode == "saved_image":
                    cand_name = str(image_file or "").strip()
                    if cand_name:
                        from pathlib import Path
                        src = Path(cand_name)
                        if not src.is_absolute():
                            src = APPROVALS_DIR / src.name
                        if src.exists() and src.is_file():
                            shot_file = src.name
                            image_meta = {"capture_mode": "saved_image", "source_file": src.name}
                    if not shot_file:
                        # 兜底：若前置截图不存在则退回全屏截图
                        cap = capture_to_file(filename=fname, region=None, window_title="", save_dir=APPROVALS_DIR)
                        shot_file = cap["filename"]
                        image_meta = {
                            "orig_width": cap["width"],
                            "orig_height": cap["height"],
                            "offset_x": cap["left"],
                            "offset_y": cap["top"],
                            "capture_mode": "full_screen",
                        }
                elif capture_mode == "web_selector":
                    if not web_selector or not web_session:
                        raise ValueError("未设置网页截图目标")
                    page = web_session._ensure_page()
                    loc = web_session._locator(page, web_selector)
                    loc.wait_for(state="visible", timeout=8000)
                    out_path = APPROVALS_DIR / fname
                    loc.screenshot(path=str(out_path))
                    box = loc.bounding_box() or {}
                    shot_file = fname
                    image_meta = {
                        "orig_width": int(box.get("width", 0)),
                        "orig_height": int(box.get("height", 0)),
                        "offset_x": int(box.get("x", 0)),
                        "offset_y": int(box.get("y", 0)),
                        "capture_mode": "web_selector",
                        "is_web_viewport": True,
                    }
                else:
                    if capture_mode == "window" and not window_title.strip():
                        raise ValueError("未设置截图窗口")
                    if capture_mode == "region" and (region or review):
                        if not region or min(region.get("width", 0), region.get("height", 0)) <= 0:
                            raise ValueError("请先框选操作区域")
                    if capture_mode not in ("window", "region", "full_screen"):
                        raise ValueError("未知截图方式")
                    cap = capture_to_file(
                        filename=fname,
                        region=region if capture_mode == "region" else None,
                        window_title=window_title if capture_mode == "window" else "",
                        save_dir=APPROVALS_DIR,
                    )
                    shot_file = cap["filename"]
                    image_meta = {
                        "orig_width": cap["width"],
                        "orig_height": cap["height"],
                        "offset_x": cap["left"],
                        "offset_y": cap["top"],
                        "capture_mode": capture_mode,
                    }
            except Exception as e:
                image_meta = {"capture_error": str(e)}

        image_meta["capture_mode"] = capture_mode
        image_meta["allow_takeover"] = on_created is not None
        if review:
            image_meta["takeover"] = review.plan.public()

        record = db.create_approval(
            run_id=run_id,
            workflow_id=workflow_id,
            workflow_name=workflow_name,
            title=title or "等待人工处理",
            prompt=prompt,
            approval_type=approval_type,
            options=options or [],
            screenshot_filename=shot_file,
            image_meta=image_meta,
            step_id=step_id,
            step_name=step_name,
            timeout_sec=timeout_sec,
        )
        aid = record["id"]

        slot = _WaitSlot(run_id, review)
        with self._lock:
            self._slots[aid] = slot

        if on_created:
            try:
                on_created(record)
            except Exception:
                pass

        self._emit("approval_created", record)
        self._send_push_notification(record, override_url=notify_webhook)

        wait_budget = float("inf") if review and timeout_sec == 0 else max(5, int(timeout_sec))
        deadline = time.monotonic() + wait_budget
        handling = False
        try:
            while True:
                if stop_checker:
                    stop_checker()
                active = bool(takeover_active and takeover_active())
                in_use = active or bool(review and review.local())
                if handling and not in_use:
                    deadline = time.monotonic() + wait_budget
                handling = in_use
                if not in_use and time.monotonic() >= deadline:
                    break
                if review and not slot.event.is_set():
                    with self._lock:
                        check = slot.check
                    result = review.poll(check is not None)
                    if result is not None:
                        if stop_checker:
                            stop_checker()
                        with self._lock:
                            if result and not slot.event.is_set() and (in_use or time.monotonic() < deadline):
                                answer = ApprovalResolveRequest(
                                    approved=True, text="remote_takeover_done",
                                    extra_vars={"taken_over": True} if active else {},
                                )
                                self._resolve_locked(aid, answer)
                            if check is not None:
                                slot.finish_check()
                if slot.event.wait(timeout=0.18):
                    return slot.payload or {"approved": False, "status": "cancelled", "text": ""}
            with self._lock:
                if slot.event.is_set():
                    return slot.payload
                db.resolve_approval_record(aid, status="timeout", response_text="")
                self._emit("approval_resolved", {"id": aid, "status": "timeout"})
            raise TimeoutError(f"人工审批「{title}」等待超过 {timeout_sec} 秒未响应")
        except Exception as e:
            with self._lock:
                if not slot.event.is_set():
                    cur = db.get_approval(aid)
                    if cur and cur["status"] == "pending":
                        db.resolve_approval_record(aid, status="cancelled", response_text=str(e))
                        self._emit("approval_resolved", {"id": aid, "status": "cancelled"})
            raise
        finally:
            with self._lock:
                self._slots.pop(aid, None)
                slot.finish_check()

    def resolve_approval(self, approval_id: str, req: ApprovalResolveRequest) -> dict[str, Any]:
        # The desktop, paired phone and timeout must agree on one final answer.
        with self._lock:
            slot = self._slots.get(approval_id)
            if not req.approved or not slot or not slot.review or slot.event.is_set():
                return self._resolve_locked(approval_id, req)
            if slot.check is None:
                slot.check = Future()
            check = slot.check
        # Never run Playwright on the HTTP thread or block another ticket.
        try:
            check.result(timeout=6)
        except TimeoutError:
            pass
        record = db.get_approval(approval_id)
        if not record:
            raise KeyError("审批任务不存在")
        return record

    def _resolve_locked(self, approval_id: str, req: ApprovalResolveRequest) -> dict[str, Any]:
        rec = db.get_approval(approval_id)
        if not rec:
            raise KeyError("审批任务不存在")
        if rec["status"] != "pending":
            return rec

        meta = rec.get("image_meta") or {}
        if meta.get("takeover") and approval_id not in self._slots:
            raise ValueError("接管流程已结束，请刷新待办")
        resp_data: dict[str, Any] = {
            "approved": bool(req.approved),
            "text": req.text,
            "choice": req.choice,
            "extra_vars": req.extra_vars or {},
        }

        # Map normalized mobile tap coordinates back to exact physical screen pixels!
        if req.click_norm_x is not None and req.click_norm_y is not None:
            ow = int(meta.get("orig_width") or 0)
            oh = int(meta.get("orig_height") or 0)
            ox = int(meta.get("offset_x") or 0)
            oy = int(meta.get("offset_y") or 0)
            abs_x = ox + int(round(req.click_norm_x * ow))
            abs_y = oy + int(round(req.click_norm_y * oh))
            resp_data["point"] = {
                "x": abs_x,
                "y": abs_y,
                "norm_x": req.click_norm_x,
                "norm_y": req.click_norm_y,
                "is_web_viewport": bool(meta.get("is_web_viewport", False)),
            }

        status = "approved" if req.approved else "rejected"
        text_val = req.text if req.text else (req.choice or "")
        updated = db.resolve_approval_record(approval_id, status=status, response_text=text_val, response_data=resp_data)

        slot = self._slots.get(approval_id)
        if slot:
            slot.payload = {
                "id": approval_id,
                "status": status,
                "approved": bool(req.approved),
                "text": text_val,
                "choice": req.choice,
                "point": resp_data.get("point"),
                "extra_vars": req.extra_vars or {},
            }
            slot.event.set()
        self._emit("approval_resolved", updated or {"id": approval_id, "status": status})
        return updated or {"id": approval_id, "status": status}

    def refresh_screenshot(self, approval_id: str) -> dict[str, Any]:
        """Re-capture desktop preview for a pending approval so mobile can inspect current screen."""
        rec = db.get_approval(approval_id)
        if not rec:
            raise KeyError("审批任务不存在")
        if rec["status"] != "pending":
            return rec
        fname = f"apr_{int(time.time() * 1000)}.png"
        meta = dict(rec.get("image_meta") or {})
        mode = meta.get("capture_mode")
        if mode not in ("full_screen", "region") or not rec.get("screenshot_filename"):
            raise ValueError("当前请求不支持刷新截图")
        region = None
        if mode == "region":
            region = dict(left=meta["offset_x"], top=meta["offset_y"],
                          width=meta["orig_width"], height=meta["orig_height"])
            if min(region["width"], region["height"]) <= 0:
                raise ValueError("截图范围无效")
        cap = capture_to_file(filename=fname, region=region, save_dir=APPROVALS_DIR)
        meta.update(orig_width=cap["width"], orig_height=cap["height"],
                    offset_x=cap["left"], offset_y=cap["top"])
        with self._lock:
            latest = db.get_approval(approval_id)
            if not latest or latest["status"] != "pending":
                return latest or rec
            return db.update_approval_screenshot(approval_id, cap["filename"], meta) or rec


approval_manager = ApprovalManager()
