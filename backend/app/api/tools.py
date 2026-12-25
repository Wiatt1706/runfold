"""Backward-compatible tools API aggregator delegating to domain-specific routers.

Sub-routers preserve exact `/api/tools/*` URL paths and test monkeypatch targets.
"""
from __future__ import annotations

from fastapi import APIRouter

from app.api.inspector import (
    CropRequest,
    ImageMatchTestReq,
    LaunchCDPReq,
    ListPickDesktopReq,
    ListPickWebReq,
    ListPreviewReq,
    OCRScanReq,
    PickTargetReq,
    TwoPointListResolveReq,
    WebPickReq,
    WebVerifyReq,
    browser_cdp_status,
    browser_detection_report,
    browser_launch_cdp,
    browser_pick_element,
    browser_pick_similar,
    browser_tabs,
    browser_verify_selector,
    crop_screen_region,
    get_windows,
    inspect_uia_tree,
    ocr_scan,
    pick_list_desktop,
    pick_list_web,
    pick_screen_point,
    preview_list_items,
    resolve_two_points_list,
    router as inspector_router,
    screen_preview,
    test_image_match,
)
from app.api.network import (
    RelayConnectReq,
    mobile_info,
    relay_client,
    relay_connect,
    relay_disconnect,
    relay_status,
    router as network_router,
    tunnel_check,
    tunnel_manager,
    tunnel_start,
    tunnel_status,
    tunnel_stop,
)
from app.api.recorder import (
    RecorderApplyFeedbackReq,
    RecorderCommitExtractReq,
    RecorderInsertReq,
    RecorderLiveApprovalReq,
    RecorderLiveExtractReq,
    RecorderScopeReq,
    RecorderStartReq,
    ToolboxOpenReq,
    recorder,
    recorder_apply_feedback,
    recorder_cancel_live_approval,
    recorder_commit_extract,
    recorder_context_data,
    recorder_insert_step,
    recorder_live_approval,
    recorder_live_extract,
    recorder_pause,
    recorder_resume,
    recorder_set_scope,
    recorder_start,
    recorder_status,
    recorder_stop,
    recorder_undo,
    router as recorder_router,
    runner,
    toolbox_close,
    toolbox_manager,
    toolbox_open,
    toolbox_status,
    widget_state,
)
from app.api.system import (
    AutostartReq,
    allow_lan_firewall,
    delete_cached_skill,
    env_check,
    get_autostart,
    list_audio_devices,
    list_cached_skills,
    router as system_router,
    toggle_autostart,
)
from app.database import db

router = APIRouter(prefix="/api/tools", tags=["tools"])
router.include_router(inspector_router)
router.include_router(recorder_router)
router.include_router(network_router)
router.include_router(system_router)
