from __future__ import annotations
from typing import Optional
from fastapi import APIRouter, HTTPException

from app.config import APPROVALS_DIR
from app.core.approval_engine import approval_manager
from app.core.runner import broadcaster, runner
from app.database import db
from app.models import ApprovalResolveRequest

router = APIRouter(prefix="/api/approvals", tags=["approvals"])


@router.get("")
def list_approvals(status: Optional[str] = None, limit: int = 60):
    return db.list_approvals(status=status, limit=limit)


@router.get("/{approval_id}")
def get_approval(approval_id: str):
    rec = db.get_approval(approval_id)
    if not rec:
        raise HTTPException(status_code=404, detail="审批任务不存在")
    if rec["status"] == "pending" and rec["approval_type"] == "remote_takeover":
        ticket = runner.run_progress(rec["run_id"]).get("phone_task")
        if ticket and ticket["id"] == approval_id and ticket.get("local"):
            rec["image_meta"]["local"] = True
    return rec


@router.post("/{approval_id}/resolve")
def resolve_approval(approval_id: str, req: ApprovalResolveRequest):
    try:
        result = approval_manager.resolve_approval(approval_id, req)
        if result["status"] == "pending":
            raise HTTPException(409, "尚未确认完成，请松开按键并检查目标后再试")
        if result["status"] != ("approved" if req.approved else "rejected"):
            raise HTTPException(409, "这条请求已结束，请刷新待办")
        return result
    except ValueError as exc:
        raise HTTPException(409, detail=str(exc))
    except KeyError:
        raise HTTPException(status_code=404, detail="审批任务不存在")


@router.post("/{approval_id}/refresh-screenshot")
def refresh_approval_screenshot(approval_id: str):
    try:
        return approval_manager.refresh_screenshot(approval_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="审批任务不存在")
    except ValueError as exc:
        raise HTTPException(409, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"刷新截图失败: {exc}")


@router.delete("/{approval_id}")
def delete_approval(approval_id: str):
    if not db.delete_approval(approval_id):
        raise HTTPException(status_code=404, detail="审批任务不存在")
    return {"ok": True}


@router.post("/test-demo")
def create_demo_approval():
    """Creates a realistic mock captcha approval card so the user can test their Runfold Mobile instantly!"""
    import time
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", (480, 180), color=(15, 23, 42))
    draw = ImageDraw.Draw(img)
    draw.rectangle((14, 14, 466, 166), outline=(6, 182, 212), width=2)
    try:
        font_lg = ImageFont.truetype(r"C:\Windows\Fonts\consolab.ttf", 52)
        font_sm = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 16)
    except Exception:
        font_lg = ImageFont.load_default()
        font_sm = font_lg
    draw.text((28, 24), "模拟登录图形验证码（手机端联调测试）", fill=(103, 232, 249), font=font_sm)
    draw.line((50, 115, 420, 88), fill=(51, 65, 85), width=3)
    draw.line((80, 75, 390, 138), fill=(71, 85, 105), width=2)
    draw.text((135, 76), "8 A 4 K", fill=(248, 250, 252), font=font_lg)
    fname = f"demo_apr_{int(time.time() * 1000)}.png"
    img.save(str(APPROVALS_DIR / fname), format="PNG")

    rec = db.create_approval(
        run_id="demo_run",
        workflow_id="demo",
        workflow_name="手机端联调测试流程",
        title="请输入模拟验证码（测试）",
        prompt="在手机客户端输入图中字符 8A4K 并提交，即可测试端到端实时回传！",
        approval_type="text_input",
        screenshot_filename=fname,
        image_meta={"orig_width": 480, "orig_height": 180, "offset_x": 0, "offset_y": 0},
        timeout_sec=600,
    )
    broadcaster.emit("approval_created", rec)
    approval_manager._send_push_notification(rec)
    return rec
