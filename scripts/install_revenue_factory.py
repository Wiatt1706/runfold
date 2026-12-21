#!/usr/bin/env python3
"""
Runfold 「幕后创收数字员工中心」一键部署脚本（工厂 1 + 工厂 2 国内双核组合拳）

功能：
1. 创建 6 张结构化多维数据池（创收_情报信源池 / 商机与情报池 / 每日成品稿件池 / 潜在客户与跟进池 / 付费订阅与客户台账 / 待发卡订单队列）
2. 创建 5 条后台并发安全（不抢键鼠）的数字员工工作流，全部内置手机端 + 飞书/企微/Bark 双提醒审批闸门：
   - 创收01 · 情报哨兵与AI日报生产（工厂1：公开信源采集 -> 去重 -> AI双稿 -> 老板手机批示 -> 自动推订阅者）
   - 创收02 · 全网痛点雷达与AI商机提案（工厂2：社区需求扫描 -> 意图打分 -> AI真诚回复起草 -> 手机拍板）
   - 创收03 · 案例种草与闲鱼小红书引流工厂（联合引流：自动生成小红书图文+封面HTML+30秒口播+闲鱼文案）
   - 创收04 · 订单审核与自动发卡履约（收银台：订单/Webhook -> 老板手机授权 -> 调 hk.runfold.top 自动发卡入账）
   - 创收05 · 经营日报与会员续费自动提醒（总管：汇总 MRR/库存/到期客户 -> 推晚报 -> 一键审批催续费或补卡）
3. 创建 5 条配套定时计划（默认关闭，先手动试跑验收，确认 AI 与推送无误后一键开启或传 --enable-schedules）
4. 初始化非敏感全局运营变量（敏感密钥如 RUNFOLD_ADMIN_SECRET 请在工作台「变量与凭据」以加密方式录入）

用法（在项目根目录运行）：
  .\backend\.venv\Scripts\python.exe scripts\install_revenue_factory.py
  .\backend\.venv\Scripts\python.exe scripts\install_revenue_factory.py --target prod
  .\backend\.venv\Scripts\python.exe scripts\install_revenue_factory.py --enable-schedules
  .\backend\.venv\Scripts\python.exe scripts\install_revenue_factory.py --force-update
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any


ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"


def _resolve_target_data_dir(target: str) -> Path | None:
    if os.environ.get("AUTOFORGE_DATA_DIR"):
        return Path(os.environ["AUTOFORGE_DATA_DIR"])
    if target == "prod":
        base = Path(os.environ.get("APPDATA") or str(Path.home()))
        return base / "AutoForgeStudio" / "data"
    if target == "dev":
        return ROOT_DIR / "data"
    return None


def _step(step_id: str, kind: str, name: str, params: dict[str, Any], **options: Any) -> dict[str, Any]:
    return {"id": step_id, "name": name, "type": kind, "params": params, **options}


_BG_SETTINGS: dict[str, Any] = {
    "human_like": False,
    "human_level": "low",
    "stealth_level": "balanced",
    "mouse_speed": 1.0,
    "default_delay_ms": 80,
    "web_action_interval_ms": 1200,
    "smart_pacing": False,
    "screenshot_on_error": False,
    "show_hud": False,
    "failsafe_corner": False,
    "timeout_sec": 600,
    "browser_mode": "cdp",
    "cdp_url": "http://127.0.0.1:9222",
    "browser_channel": "chrome",
    "headless": False,
}


# ---------------------------------------------------------------------------
# 1. 多维数据池定义（6 张业务核心表）
# ---------------------------------------------------------------------------
def build_pool_specs() -> list[dict[str, Any]]:
    return [
        {
            "name": "创收_情报信源池",
            "description": "工厂1输入源：公开 RSS / Atom / JSON 接口列表。老板可随时增删细分行业信源（政采/跨境/AI/垂直社区）",
            "mode": "cycle",
            "fields": [
                {"name": "信源名称", "field_key": "name", "field_type": "text"},
                {
                    "name": "所属赛道",
                    "field_key": "category",
                    "field_type": "select",
                    "config": {"options": ["AI自动化", "独立开发", "跨境电商", "政采招标", "行业动态"]},
                },
                {
                    "name": "抓取方式",
                    "field_key": "fetch_type",
                    "field_type": "select",
                    "config": {"options": ["rss", "v2ex_json", "github_search", "json_api"]},
                },
                {"name": "信源地址", "field_key": "url", "field_type": "text"},
                {"name": "过滤关键词", "field_key": "keywords", "field_type": "text"},
                {"name": "启用", "field_key": "enabled", "field_type": "boolean"},
            ],
            "items": [
                {
                    "name": "36氪快讯 RSS",
                    "category": "行业动态",
                    "fetch_type": "rss",
                    "url": "https://36kr.com/feed",
                    "keywords": "AI,Agent,自动化,电商,出海,SaaS,效率,工具,RPA,副业,开源",
                    "enabled": True,
                },
                {
                    "name": "少数派首页 RSS",
                    "category": "AI自动化",
                    "fetch_type": "rss",
                    "url": "https://sspai.com/feed",
                    "keywords": "自动化,效率,AI,工作流,工具,Windows,远程,脚本,快捷指令",
                    "enabled": True,
                },
                {
                    "name": "阮一峰科技爱好者周刊 RSS",
                    "category": "独立开发",
                    "fetch_type": "rss",
                    "url": "https://www.ruanyifeng.com/blog/atom.xml",
                    "keywords": "AI,开源,工具,独立开发,自动化,MCP,变现,周刊",
                    "enabled": True,
                },
                {
                    "name": "V2EX 热门讨论 JSON",
                    "category": "独立开发",
                    "fetch_type": "v2ex_json",
                    "url": "https://www.v2ex.com/api/topics/hot.json",
                    "keywords": "AI,自动化,远程,副业,独立开发,外包,脚本,SaaS,出海,MCP,Claude",
                    "enabled": True,
                },
                {
                    "name": "GitHub 热门 AI Agent / MCP 新项目",
                    "category": "AI自动化",
                    "fetch_type": "github_search",
                    "url": "https://api.github.com/search/repositories?q=mcp+OR+desktop+agent+OR+rpa+stars:>80&sort=updated&order=desc&per_page=10",
                    "keywords": "",
                    "enabled": True,
                },
            ],
        },
        {
            "name": "创收_商机与情报池",
            "description": "工厂1采集沉淀库：自动按 URL/标题哈希去重，AI 打分并归档高价值情报与变现切入点",
            "mode": "consume_once",
            "fields": [
                {"name": "去重键", "field_key": "dedupe_key", "field_type": "text"},
                {"name": "来源", "field_key": "source", "field_type": "text"},
                {"name": "赛道", "field_key": "category", "field_type": "text"},
                {"name": "标题", "field_key": "title", "field_type": "text"},
                {"name": "原文链接", "field_key": "url", "field_type": "text"},
                {"name": "原始摘要", "field_key": "summary", "field_type": "text"},
                {"name": "AI价值分", "field_key": "ai_score", "field_type": "number"},
                {"name": "AI变现解读", "field_key": "ai_angle", "field_type": "text"},
                {
                    "name": "状态",
                    "field_key": "stage",
                    "field_type": "select",
                    "config": {"options": ["待编排", "已入选日报", "已发布引流", "已归档"]},
                },
                {"name": "采集时间", "field_key": "captured_at", "field_type": "text"},
            ],
            "items": [],
        },
        {
            "name": "创收_每日成品稿件池",
            "description": "数字员工产出的成品库：含付费完整日报、小红书引流帖、闲鱼爆款文案及本地 HTML 封面路径",
            "mode": "consume_once",
            "fields": [
                {"name": "期号日期", "field_key": "issue_date", "field_type": "text"},
                {
                    "name": "内容类型",
                    "field_key": "product_type",
                    "field_type": "select",
                    "config": {"options": ["付费完整日报", "小红书引流帖", "短视频分镜脚本", "闲鱼商品文案"]},
                },
                {"name": "标题", "field_key": "title", "field_type": "text"},
                {"name": "正文Markdown", "field_key": "content_md", "field_type": "text"},
                {"name": "条目数", "field_key": "item_count", "field_type": "number"},
                {
                    "name": "审批状态",
                    "field_key": "stage",
                    "field_type": "select",
                    "config": {"options": ["待老板审批", "已批准分发", "仅存档待改", "已拒绝"]},
                },
                {"name": "本地导出路径", "field_key": "output_file", "field_type": "text"},
            ],
            "items": [],
        },
        {
            "name": "创收_潜在客户与跟进池",
            "description": "工厂2商机库：数字员工全网扫描发现的真实自动化/远控/外包痛点帖，附 AI 起草的真诚回复建议",
            "mode": "consume_once",
            "fields": [
                {"name": "线索唯一键", "field_key": "lead_key", "field_type": "text"},
                {
                    "name": "来源渠道",
                    "field_key": "channel",
                    "field_type": "select",
                    "config": {"options": ["V2EX", "GitHub", "小红书", "闲鱼", "知乎", "其他"]},
                },
                {"name": "需求标题", "field_key": "title", "field_type": "text"},
                {"name": "帖子链接", "field_key": "url", "field_type": "text"},
                {"name": "痛点摘要", "field_key": "pain_point", "field_type": "text"},
                {"name": "意向评分", "field_key": "intent_score", "field_type": "number"},
                {"name": "预估客单", "field_key": "est_offer", "field_type": "text"},
                {"name": "AI真诚回复草稿", "field_key": "ai_proposal", "field_type": "text"},
                {
                    "name": "跟进阶段",
                    "field_key": "stage",
                    "field_type": "select",
                    "config": {"options": ["待审批触达", "已批准跟进", "已触达", "已成交", "已忽略"]},
                },
                {"name": "发现时间", "field_key": "captured_at", "field_type": "text"},
            ],
            "items": [],
        },
        {
            "name": "创收_付费订阅与客户台账",
            "description": "核心资产表：记录所有付费日报会员、Runfold Pro/Ultra 订阅客户及托管客户，自动算 MRR 并催续费",
            "mode": "cycle",
            "fields": [
                {"name": "客户称呼", "field_key": "customer_name", "field_type": "text"},
                {
                    "name": "订阅套餐",
                    "field_key": "plan",
                    "field_type": "select",
                    "config": {"options": ["情报月卡", "Runfold_Pro", "Runfold_Ultra", "定制托管", "内部预览"]},
                },
                {"name": "联系方式", "field_key": "contact", "field_type": "text"},
                {"name": "专属推送Webhook", "field_key": "push_webhook", "field_type": "text"},
                {
                    "name": "推送类型",
                    "field_key": "push_type",
                    "field_type": "select",
                    "config": {"options": ["global_default", "feishu", "wecom", "dingtalk", "bark", "generic", "none"]},
                },
                {"name": "已发卡密", "field_key": "license_code", "field_type": "text"},
                {"name": "到期日期", "field_key": "expire_date", "field_type": "text"},
                {"name": "折算月费RMB", "field_key": "monthly_rmb", "field_type": "number"},
                {"name": "生效中", "field_key": "active", "field_type": "boolean"},
                {"name": "最近推送时间", "field_key": "last_pushed", "field_type": "text"},
                {"name": "备注", "field_key": "note", "field_type": "text"},
            ],
            "items": [
                {
                    "customer_name": "老板本人(测试预览席位)",
                    "plan": "内部预览",
                    "contact": "本机/手机端",
                    "push_webhook": "",
                    "push_type": "global_default",
                    "license_code": "",
                    "expire_date": "2099-12-31",
                    "monthly_rmb": 0,
                    "active": True,
                    "last_pushed": "",
                    "note": "默认使用全局通知 Webhook 接收每日完整付费日报预览；新增真实付费会员直接往此表加行即可",
                }
            ],
        },
        {
            "name": "创收_待发卡订单队列",
            "description": "工厂2收银台：在电脑/手机端填入新成交订单（或 Webhook 推送），老板点批准即自动调香港机发卡并记账",
            "mode": "consume_once",
            "fields": [
                {"name": "订单号", "field_key": "order_no", "field_type": "text"},
                {"name": "买家昵称", "field_key": "buyer_name", "field_type": "text"},
                {"name": "发货联系/Webhook", "field_key": "contact", "field_type": "text"},
                {
                    "name": "商品SKU",
                    "field_key": "sku",
                    "field_type": "select",
                    "config": {"options": ["7天体验卡", "Pro月卡", "Pro年卡", "Ultra多机月卡", "情报订阅月卡"]},
                },
                {"name": "实付金额RMB", "field_key": "amount_rmb", "field_type": "number"},
                {
                    "name": "卡密档位",
                    "field_key": "tier",
                    "field_type": "select",
                    "config": {"options": ["pro", "ultra", "intel_only"]},
                },
                {"name": "有效天数", "field_key": "days", "field_type": "number"},
                {"name": "可绑电脑数", "field_key": "max_devices", "field_type": "number"},
                {"name": "已生成卡密", "field_key": "license_code", "field_type": "text"},
                {
                    "name": "履约状态",
                    "field_key": "stage",
                    "field_type": "select",
                    "config": {"options": ["待发卡", "已发卡", "已取消"]},
                },
            ],
            "items": [],
        },
    ]


# ---------------------------------------------------------------------------
# 2. 公共辅助代码片段（嵌入工作流，确保每条工作流完全独立、零外部模块依赖）
# ---------------------------------------------------------------------------
_WEBHOOK_HELPER_SNIPPET = r'''
def _send_webhook(url, wtype, title, body):
    import httpx
    from app.database import db as _db
    cfg = _db.get_global_config()
    target_url = (url or "").strip()
    target_type = (wtype or "global_default").strip()
    if target_type == "none":
        return False, "disabled"
    if target_type == "global_default" or not target_url:
        target_url = (cfg.notify_webhook_url or "").strip()
        target_type = (cfg.notify_webhook_type or "generic").strip()
    if not target_url:
        return False, "未配置全局通知 Webhook（可在系统设置 → 推送通知填写飞书/企微/Bark）"
    try:
        with httpx.Client(timeout=12.0) as client:
            if target_type == "bark":
                r = client.post(target_url, json={"title": title, "body": body[:2000], "group": "Runfold创收"})
            elif target_type == "feishu":
                r = client.post(target_url, json={"msg_type": "text", "content": {"text": f"{title}\n\n{body[:3800]}"}})
            elif target_type == "dingtalk":
                r = client.post(target_url, json={"msgtype": "text", "text": {"content": f"{title}\n\n{body[:3800]}"}})
            elif target_type == "wecom":
                r = client.post(target_url, json={"msgtype": "markdown", "markdown": {"content": f"### {title}\n{body[:3800]}"}})
            elif target_type == "ntfy":
                r = client.post(target_url, content=body[:2000].encode("utf-8"), headers={"Title": title[:120].encode("utf-8")})
            else:
                r = client.post(target_url, json={"title": title, "body": body})
            return r.is_success, f"HTTP {r.status_code}"
    except Exception as exc:
        return False, str(exc)
'''


# ---------------------------------------------------------------------------
# 3. 5 条数字员工工作流定义
# ---------------------------------------------------------------------------
def build_workflow_specs() -> list[dict[str, Any]]:
    # =========================================================================
    # 数字员工 01：情报哨兵与 AI 日报生产（工厂 1）
    # =========================================================================
    wf01_step1_collect = r'''
import datetime, hashlib, html, re
import xml.etree.ElementTree as ET
import httpx
from app.database import db

pool = db.get_pool("创收_情报信源池", include_items=True) or {}
sources = pool.get("items") or []
max_per_source = int(vars.get("max_items_per_source") or 8)
now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")

def _clean(text):
    s = html.unescape(re.sub(r"<[^>]+>", " ", str(text or "")))
    return re.sub(r"\s+", " ", s).strip()

def _parse_rss(xml_text):
    out = []
    root = ET.fromstring(xml_text.encode("utf-8", errors="ignore"))
    # RSS 2.0 <item>
    items = root.findall(".//item")
    if items:
        for it in items:
            title = _clean(it.findtext("title") or "")
            link = (it.findtext("link") or "").strip()
            desc = _clean(it.findtext("description") or "")[:360]
            if title and link:
                out.append({"title": title, "url": link, "summary": desc})
        return out
    # Atom <entry>
    for el in root.iter():
        if el.tag.endswith("entry"):
            title, link, desc = "", "", ""
            for ch in el:
                tag = ch.tag.split("}")[-1]
                if tag == "title" and not title:
                    title = _clean("".join(ch.itertext()))
                elif tag == "link" and not link:
                    link = (ch.attrib.get("href") or (ch.text or "")).strip()
                elif tag in ("summary", "content") and not desc:
                    desc = _clean("".join(ch.itertext()))[:360]
            if title and link:
                out.append({"title": title, "url": link, "summary": desc})
    return out

headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Runfold-IntelBot/1.0"}
fresh_items = []
source_stats = []

with httpx.Client(timeout=15.0, follow_redirects=True, headers=headers) as client:
    for row in sources:
        ctx.check_stop()
        cells = row.get("runtime_value") or row.get("value") or {}
        if not isinstance(cells, dict) or cells.get("enabled") is False:
            continue
        sname = str(cells.get("name") or "未命名信源").strip()
        cat = str(cells.get("category") or "行业动态").strip()
        ftype = str(cells.get("fetch_type") or "rss").strip()
        url = str(cells.get("url") or "").strip()
        kws = [k.strip().lower() for k in str(cells.get("keywords") or "").replace("，", ",").split(",") if k.strip()]
        if not url:
            continue
        try:
            resp = client.get(url)
            resp.raise_for_status()
            parsed = []
            if ftype == "rss":
                parsed = _parse_rss(resp.text)
            elif ftype == "v2ex_json":
                for t in (resp.json() or []):
                    parsed.append({
                        "title": _clean(t.get("title")),
                        "url": str(t.get("url") or f"https://www.v2ex.com/t/{t.get('id')}"),
                        "summary": _clean(t.get("content") or "")[:360],
                    })
            elif ftype == "github_search":
                for repo in ((resp.json() or {}).get("items") or []):
                    parsed.append({
                        "title": f"{repo.get('full_name')} (★{repo.get('stargazers_count', 0)})",
                        "url": str(repo.get("html_url") or ""),
                        "summary": _clean(repo.get("description") or "")[:360],
                    })
            elif ftype == "json_api":
                data = resp.json()
                arr = data if isinstance(data, list) else (data.get("items") or data.get("data") or [])
                for obj in arr:
                    if isinstance(obj, dict):
                        parsed.append({
                            "title": _clean(obj.get("title") or obj.get("name") or ""),
                            "url": str(obj.get("url") or obj.get("link") or ""),
                            "summary": _clean(obj.get("summary") or obj.get("description") or "")[:360],
                        })

            added_here = 0
            for item in parsed:
                if added_here >= max_per_source:
                    break
                blob = (item["title"] + " " + item["summary"]).lower()
                if kws and not any(k in blob for k in kws):
                    continue
                dkey = hashlib.md5((item["url"] or item["title"]).encode("utf-8")).hexdigest()[:16]
                if db.find_pool_rows("创收_商机与情报池", field_ident="dedupe_key", op="eq", value=dkey, limit=1):
                    continue
                record = {
                    "dedupe_key": dkey,
                    "source": sname,
                    "category": cat,
                    "title": item["title"][:160],
                    "url": item["url"][:400],
                    "summary": item["summary"][:400],
                    "ai_score": 0,
                    "ai_angle": "",
                    "stage": "待编排",
                    "captured_at": now_str,
                }
                db.create_pool_row("创收_商机与情报池", record, status="available")
                fresh_items.append(record)
                added_here += 1
            source_stats.append(f"{sname}:+{added_here}")
        except Exception as exc:
            source_stats.append(f"{sname}:跳过({str(exc)[:40]})")
            ctx.log(f"信源「{sname}」拉取异常，已隔离跳过：{exc}", "warn")

vars["new_intel_count"] = len(fresh_items)
vars["fresh_intel_items"] = fresh_items[:25]
vars["source_stats_text"] = " | ".join(source_stats)
pending_edit = db.find_pool_rows("创收_商机与情报池", field_ident="stage", op="eq", value="待编排", limit=1)
vars["has_intel_work"] = bool(fresh_items or pending_edit)
ctx.log(f"📡 情报哨兵巡检完成，新增去重情报 {len(fresh_items)} 条（{vars['source_stats_text']}）", "success")
'''

    wf01_step2_ai_edit = r'''
import datetime, html, json
from pathlib import Path
from app.config import DATA_DIR
from app.database import db

today = datetime.datetime.now().strftime("%Y-%m-%d")
niche = str(ctx.globals.get("REVENUE_NICHE") or vars.get("niche") or "AI 自动化与个人商业变现")
brand = str(ctx.globals.get("REVENUE_BRAND_NAME") or vars.get("brand_name") or "Runfold 数字员工早报")
cta = str(ctx.globals.get("REVENUE_OFFER_CTA") or "评论「早报」或私信获取完整每日商机清单 + 免费自动化工作台")

# 同时拉取本次新入池 + 历史待编排条目，确保即使断点续跑也能出稿
items = list(vars.get("fresh_intel_items") or [])
if not items:
    rows = db.find_pool_rows("创收_商机与情报池", field_ident="stage", op="eq", value="待编排", limit=20)
    items = [(r.get("runtime_value") or r.get("value") or {}) for r in rows]

brief_lines = []
for idx, it in enumerate(items[:20], 1):
    brief_lines.append(f"{idx}. [{it.get('source')}|{it.get('category')}] {it.get('title')}\n   摘要: {it.get('summary')}\n   链接: {it.get('url')}")
raw_digest = "\n".join(brief_lines)

ai_result = None
try:
    prompt = (
        f"你是「{brand}」的商业总编，面向关注「{niche}」的付费订阅者和中小老板。\n"
        f"请从下面今日采集的 {len(items[:20])} 条公开动态中，筛选出最具商业/实操/赚钱价值的 Top 6 条，严格返回 JSON：\n"
        "{\n"
        '  "issue_title": "吸睛但不标题党的今日付费日报主标题（22字内）",\n'
        '  "top_items": [\n'
        '    {"index": 1, "score": 92, "title": "精炼标题", "why_it_matters": "为什么值得关注（商业/效率角度）", "action_tip": "普通人/小团队立刻能抄的变现或落地动作", "url": "原链接"}\n'
        "  ],\n"
        '  "xhs_title": "适合小红书/即刻的高点击免费引流标题（20字内）",\n'
        '  "xhs_body": "300字以内小红书引流短帖正文，给3条干货钩子但隐藏完整链接与细节，结尾自然引导订阅完整日报"\n'
        "}\n\n原始采集条目：\n" + raw_digest
    )
    resp = ctx.ai.ask(prompt=prompt, system="你是顶级商业情报主编，只返回合法 JSON。", expect_json=True, temperature=0.35)
    if isinstance(resp, dict) and resp.get("top_items"):
        ai_result = resp
except Exception as exc:
    ctx.log(f"ℹ AI 大模型未配置或调用失败，已自动降级为规则精选模式：{exc}", "warn")

if ai_result:
    issue_title = str(ai_result.get("issue_title") or f"{brand} · {today} 精选商机").strip()
    top_items = list(ai_result.get("top_items") or [])[:8]
    xhs_title = str(ai_result.get("xhs_title") or f"{today} 搞钱与自动化必看 3 条新机会").strip()
    xhs_body = str(ai_result.get("xhs_body") or "").strip()
else:
    issue_title = f"{brand} · {today} 每日精选（规则版）"
    top_items = [
        {
            "index": i,
            "score": 80,
            "title": it.get("title", ""),
            "why_it_matters": it.get("summary") or f"来自 {it.get('source')} 的最新热点动态。",
            "action_tip": "可评估是否转化为行业模板、自动化服务案例或内容选题。",
            "url": it.get("url", ""),
        }
        for i, it in enumerate(items[:6], 1)
    ]
    xhs_title = f"{today} AI 与自动化值得关注的 {len(top_items)} 个信号"
    xhs_body = "\n".join([f"🔹 {x['title']}" for x in top_items[:3]]) + f"\n\n完整版含原文链接、商业拆解与可复用工作流。\n👉 {cta}"

# 组装付费完整日报 Markdown
paid_lines = [f"# {issue_title}", f"> 发布日期：{today} · 出品：{brand}", ""]
for rank, x in enumerate(top_items, 1):
    paid_lines.append(f"## {rank}. {x.get('title')}（价值分：{x.get('score', 80)}）")
    paid_lines.append(f"- **商业解读**：{x.get('why_it_matters', '')}")
    paid_lines.append(f"- **可执行动作**：{x.get('action_tip', '')}")
    if x.get("url"):
        paid_lines.append(f"- **直达链接**：{x.get('url')}")
    paid_lines.append("")
paid_lines.append(f"---\n由 Runfold 数字员工全自动采编 · 如需定制专属行业信源请联系管理员。")
paid_md = "\n".join(paid_lines)

# 组装引流短帖 Markdown
teaser_md = f"# {xhs_title}\n\n{xhs_body}\n\n👉 {cta}\n\n#AI自动化 #数字员工 #效率工具 #副业变现 #一人公司"

# 同步落盘：Markdown + 可直接截图发小红书的精美 HTML 卡片
out_dir = DATA_DIR / "revenue_outputs" / today
out_dir.mkdir(parents=True, exist_ok=True)
paid_file = out_dir / "paid_daily_report.md"
teaser_file = out_dir / "public_teaser_post.md"
card_file = out_dir / "xiaohongshu_cover.html"

paid_file.write_text(paid_md, encoding="utf-8")
teaser_file.write_text(teaser_md, encoding="utf-8")

bullets_html = "".join(
    f"<li><b>{html.escape(str(x.get('title', ''))[:42])}</b><span>{html.escape(str(x.get('action_tip', ''))[:58])}</span></li>"
    for x in top_items[:4]
)
card_html = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>{html.escape(xhs_title)}</title>
<style>body{{margin:0;background:#0f172a;display:flex;justify-content:center;padding:32px;font-family:'Microsoft YaHei',sans-serif;}}
.card{{width:600px;background:linear-gradient(145deg,#111827,#1e293b);color:#f8fafc;border-radius:28px;padding:42px;box-shadow:0 24px 60px rgba(0,0,0,.45);border:1px solid rgba(148,163,184,.25);}}
.tag{{display:inline-block;background:#10b981;color:#052e16;font-weight:700;padding:6px 14px;border-radius:999px;font-size:14px;}}
h1{{font-size:32px;line-height:1.3;margin:18px 0 24px;color:#fff;}}
ul{{list-style:none;padding:0;margin:0;display:grid;gap:14px;}}
li{{background:rgba(255,255,255,.06);border-left:4px solid #38bdf8;padding:14px 16px;border-radius:12px;}}
li b{{display:block;font-size:17px;margin-bottom:4px;color:#e2e8f0;}}
li span{{font-size:14px;color:#94a3b8;}}
.foot{{margin-top:26px;padding-top:16px;border-top:1px dashed rgba(148,163,184,.3);font-size:14px;color:#38bdf8;display:flex;justify-content:space-between;}}</style></head>
<body><div class="card"><span class="tag">{html.escape(brand)} · {today}</span><h1>{html.escape(xhs_title)}</h1><ul>{bullets_html}</ul>
<div class="foot"><span>🤖 Runfold 数字员工每日 07:00 自动采编</span><span>{len(top_items)} 条精选</span></div></div></body></html>"""
card_file.write_text(card_html, encoding="utf-8")

# 写入「创收_每日成品稿件池」
paid_row = db.create_pool_row("创收_每日成品稿件池", {
    "issue_date": today,
    "product_type": "付费完整日报",
    "title": issue_title,
    "content_md": paid_md,
    "item_count": len(top_items),
    "stage": "待老板审批",
    "output_file": str(paid_file),
}, status="available")

teaser_row = db.create_pool_row("创收_每日成品稿件池", {
    "issue_date": today,
    "product_type": "小红书引流帖",
    "title": xhs_title,
    "content_md": teaser_md,
    "item_count": len(top_items),
    "stage": "待老板审批",
    "output_file": str(card_file),
}, status="available")

# 回写原始情报池状态
for it in items[:20]:
    dkey = it.get("dedupe_key")
    if dkey:
        found = db.find_pool_rows("创收_商机与情报池", field_ident="dedupe_key", op="eq", value=dkey, limit=1)
        if found:
            db.patch_pool_row("创收_商机与情报池", found[0]["id"], cells={"stage": "已入选日报"}, status="consumed")

preview_titles = "\n".join([f"{i}. {x.get('title')}" for i, x in enumerate(top_items[:5], 1)])
vars["today_issue_title"] = issue_title
vars["today_xhs_title"] = xhs_title
vars["today_preview_titles"] = preview_titles
vars["today_paid_md"] = paid_md
vars["today_teaser_md"] = teaser_md
vars["paid_row_id"] = paid_row["id"]
vars["teaser_row_id"] = teaser_row["id"]
vars["card_file_path"] = str(card_file)
ctx.log(f"✍️ AI 总编已生成付费日报 + 小红书引流帖与封面卡片：{card_file}", "success")
'''

    wf01_step4_distribute = _WEBHOOK_HELPER_SNIPPET + r'''
import datetime
from app.database import db

decision = str(vars.get("boss_intel_decision") or "").strip()
now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
today_str = datetime.datetime.now().strftime("%Y-%m-%d")

if "暂缓" in decision or not vars.get("boss_intel_decision_approved", True):
    if vars.get("paid_row_id"):
        db.patch_pool_row("创收_每日成品稿件池", vars["paid_row_id"], cells={"stage": "仅存档待改"})
    ctx.log("⏸ 老板选择暂缓分发，稿件已保留在本地与「创收_每日成品稿件池」待改。", "warn")
else:
    subs_pool = db.get_pool("创收_付费订阅与客户台账", include_items=True) or {}
    sent_ok = 0
    sent_skip = 0
    for row in (subs_pool.get("items") or []):
        cells = row.get("runtime_value") or row.get("value") or {}
        if not isinstance(cells, dict) or cells.get("active") is False:
            continue
        plan = str(cells.get("plan") or "")
        if plan not in ("情报月卡", "定制托管", "内部预览", "Runfold_Ultra"):
            continue
        exp = str(cells.get("expire_date") or "2099-12-31").strip()
        if exp and exp < today_str:
            sent_skip += 1
            continue
        ok, msg = _send_webhook(
            cells.get("push_webhook", ""),
            cells.get("push_type", "global_default"),
            f"📰 {vars.get('today_issue_title', '每日商机日报')}",
            str(vars.get("today_paid_md") or ""),
        )
        if ok:
            sent_ok += 1
            db.patch_pool_row("创收_付费订阅与客户台账", row["id"], cells={"last_pushed": now_str})
        else:
            sent_skip += 1
            ctx.log(f"推送给「{cells.get('customer_name')}」未发送：{msg}", "warn")

    if vars.get("paid_row_id"):
        db.patch_pool_row("创收_每日成品稿件池", vars["paid_row_id"], cells={"stage": "已批准分发"}, status="consumed")

    if "引流帖" in decision and "不生成" not in decision:
        _send_webhook(
            "",
            "global_default",
            f"🔥 今日小红书/即刻引流帖已就绪：{vars.get('today_xhs_title', '')}",
            f"{vars.get('today_teaser_md', '')}\n\n🖼️ 封面HTML（浏览器打开截图即发）：{vars.get('card_file_path', '')}",
        )
        if vars.get("teaser_row_id"):
            db.patch_pool_row("创收_每日成品稿件池", vars["teaser_row_id"], cells={"stage": "已批准分发"}, status="consumed")

    ctx.log(f"🚀 日报分发完毕：成功触达 {sent_ok} 位在期会员，跳过 {sent_skip} 位。", "success")
'''

    # =========================================================================
    # 数字员工 02：全网痛点雷达与 AI 商机提案（工厂 2）
    # =========================================================================
    wf02_step1_hunt = r'''
import datetime, hashlib, html, re
import httpx
from app.database import db

now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
pain_keywords = [
    k.strip().lower()
    for k in str(vars.get("pain_keywords") or "自动化,RPA,影刀,脚本,远程控制,远程办公,录单,对账,批量,外包,代写,Claude,ComfyUI,MCP,定时,桌面,爬虫,数据整理").replace("，", ",").split(",")
    if k.strip()
]

def _clean(text):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", str(text or "")))).strip()

candidates = []
headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Runfold-LeadRadar/1.0"}

with httpx.Client(timeout=15.0, follow_redirects=True, headers=headers) as client:
    # 源 1：V2EX 最新与热门公开主题（高密度开发者/外包/效率痛点）
    for vurl in ("https://www.v2ex.com/api/topics/latest.json", "https://www.v2ex.com/api/topics/hot.json"):
        try:
            r = client.get(vurl)
            if r.is_success:
                for t in (r.json() or []):
                    title = _clean(t.get("title"))
                    body = _clean(t.get("content") or "")[:420]
                    blob = (title + " " + body).lower()
                    matched_kws = [k for k in pain_keywords if k in blob]
                    if matched_kws:
                        candidates.append({
                            "channel": "V2EX",
                            "title": title,
                            "url": str(t.get("url") or f"https://www.v2ex.com/t/{t.get('id')}"),
                            "pain_point": body or title,
                            "hits": matched_kws,
                        })
        except Exception as exc:
            ctx.log(f"V2EX 线索雷达拉取跳过：{exc}", "warn")

    # 源 2：GitHub 公开求助 Issues（自动化 / Windows MCP / 远程接管刚需）
    try:
        gh_url = "https://api.github.com/search/issues?q=(windows+automation+OR+mcp+desktop+OR+rpa)+is:issue+is:open&sort=created&order=desc&per_page=8"
        r = client.get(gh_url)
        if r.is_success:
            for it in ((r.json() or {}).get("items") or []):
                candidates.append({
                    "channel": "GitHub",
                    "title": _clean(it.get("title")),
                    "url": str(it.get("html_url") or ""),
                    "pain_point": _clean(it.get("body") or "")[:420],
                    "hits": ["github-automation"],
                })
    except Exception as exc:
        ctx.log(f"GitHub 线索雷达拉取跳过：{exc}", "warn")

fresh_leads = []
seen_local = set()
for c in candidates:
    lkey = hashlib.md5((c["url"] or c["title"]).encode("utf-8")).hexdigest()[:16]
    if lkey in seen_local:
        continue
    seen_local.add(lkey)
    if db.find_pool_rows("创收_潜在客户与跟进池", field_ident="lead_key", op="eq", value=lkey, limit=1):
        continue
    c["lead_key"] = lkey
    c["captured_at"] = now_str
    fresh_leads.append(c)

vars["fresh_leads"] = fresh_leads[:12]
vars["fresh_lead_count"] = len(fresh_leads[:12])
ctx.log(f"🎯 痛点雷达扫描完成，新发现潜在商机候选 {len(fresh_leads[:12])} 条。", "success")
'''

    wf02_step2_qualify = r'''
import datetime
from pathlib import Path
from app.config import DATA_DIR
from app.database import db

leads = list(vars.get("fresh_leads") or [])
today = datetime.datetime.now().strftime("%Y-%m-%d")
scored = []

for ld in leads[:8]:
    ctx.check_stop()
    score = 68 + min(25, len(ld.get("hits") or []) * 6)
    est_offer = "Runfold Pro月卡(¥25) / 轻量定制(¥500+)"
    proposal = (
        f"看到你在问「{ld['title'][:36]}」。如果是 Windows 桌面+网页重复操作或挂机怕卡弹窗，"
        f"我开源并维护了一套本地自动化+12ms 手机异常接管工具（runfold.top），基础版免费，"
        f"如果你不想自己折腾脚本也可以发一下具体步骤，我可以帮你评估下做成定时流程。"
    )
    try:
        prompt = (
            "你是温和专业、绝不推销硬广的技术顾问，产品是 Runfold（Windows 桌面+网页自动化、多维数据池、MCP、12ms 手机异常接管，基础版免费，Pro ¥25/月，也可承接 ¥500-¥3000 定制或 ¥1980 数字员工小盒子）。\n"
            f"请评估下面这条社区帖子是否是真实可转化商机，返回严格 JSON：\n"
            '{"intent_score": 0到100整数, "est_offer": "最匹配报价档位", "pain_summary": "一句话总结痛点", "sincere_reply": "120字以内极度真诚、先给实用思路再自然带出解决方案的回复，禁止广告味"}\n\n'
            f"渠道：{ld['channel']}\n标题：{ld['title']}\n正文：{ld['pain_point']}"
        )
        res = ctx.ai.ask(prompt=prompt, system="只输出合法 JSON。", expect_json=True, temperature=0.3)
        if isinstance(res, dict):
            score = int(res.get("intent_score") or score)
            est_offer = str(res.get("est_offer") or est_offer)[:80]
            ld["pain_point"] = str(res.get("pain_summary") or ld["pain_point"])[:260]
            proposal = str(res.get("sincere_reply") or proposal)[:450]
    except Exception:
        pass

    row = db.create_pool_row("创收_潜在客户与跟进池", {
        "lead_key": ld["lead_key"],
        "channel": ld["channel"],
        "title": ld["title"][:160],
        "url": ld["url"][:400],
        "pain_point": ld["pain_point"][:360],
        "intent_score": score,
        "est_offer": est_offer,
        "ai_proposal": proposal,
        "stage": "待审批触达",
        "captured_at": ld["captured_at"],
    }, status="available")
    scored.append({"row_id": row["id"], "score": score, "offer": est_offer, "proposal": proposal, **ld})

scored.sort(key=lambda x: x["score"], reverse=True)
top_leads = scored[:5]

# 生成一键复制跟进清单
out_dir = DATA_DIR / "revenue_outputs" / today
out_dir.mkdir(parents=True, exist_ok=True)
reply_file = out_dir / "today_leads_replies.md"
md_lines = [f"# 🎯 今日精选高意向商机与回复包（{today}）", ""]
for idx, x in enumerate(top_leads, 1):
    md_lines.append(f"## {idx}. [{x['channel']}] {x['title']}（意向分：{x['score']} · {x['offer']}）")
    md_lines.append(f"- 链接：{x['url']}")
    md_lines.append(f"- 痛点：{x['pain_point']}")
    md_lines.append(f"- **建议回复（复制即用）**：\n> {x['proposal']}\n")
reply_file.write_text("\n".join(md_lines), encoding="utf-8")

vars["top_leads"] = top_leads
vars["lead_brief_text"] = "\n".join([f"{i}. [{x['channel']}|{x['score']}分] {x['title'][:34]} → {x['offer']}" for i, x in enumerate(top_leads, 1)])
vars["lead_reply_file"] = str(reply_file)
ctx.log(f"📋 已入库 {len(scored)} 条商机，Top {len(top_leads)} 回复包已生成：{reply_file}", "success")
'''

    wf02_step4_approve_action = _WEBHOOK_HELPER_SNIPPET + r'''
from app.database import db

decision = str(vars.get("boss_lead_decision") or "")
top_leads = list(vars.get("top_leads") or [])

if "忽略" in decision or not vars.get("boss_lead_decision_approved", True):
    for x in top_leads:
        db.patch_pool_row("创收_潜在客户与跟进池", x["row_id"], cells={"stage": "已忽略"}, status="consumed")
    ctx.log("已按老板指示忽略本批线索。", "info")
elif "批准" in decision:
    lines = []
    for i, x in enumerate(top_leads, 1):
        db.patch_pool_row("创收_潜在客户与跟进池", x["row_id"], cells={"stage": "已批准跟进"})
        lines.append(f"【{i}】{x['title']}\n链接：{x['url']}\n建议回复：{x['proposal']}\n")
    _send_webhook(
        "",
        "global_default",
        f"🎯 老板已批准跟进 {len(top_leads)} 条高意向商机",
        "\n".join(lines) + f"\n完整回复文件：{vars.get('lead_reply_file', '')}",
    )
    ctx.log(f"✅ 已标记 {len(top_leads)} 条商机为「已批准跟进」并把回复包推送至你的飞书/企微/Bark。", "success")
else:
    ctx.log("📌 本批商机保持「待审批触达」归档观察。", "info")
'''

    # =========================================================================
    # 数字员工 03：案例种草与闲鱼小红书引流工厂（联合引流）
    # =========================================================================
    wf03_step1_generate = r'''
import datetime, html
from pathlib import Path
from app.config import DATA_DIR
from app.database import db

today = datetime.datetime.now().strftime("%Y-%m-%d")
angles = [
    ("电商/财务自动对账解放文员", "电脑定时自动跑多平台对账与录单，遇到验证码手机弹窗 12ms 点一下继续跑，不请假不交社保的数字员工"),
    ("Claude Code / ComfyUI 手机远程值守", "出门喝咖啡也能看家里电脑跑 AI 编程/出图，报错秒推手机，12ms 远程接管语音下指令继续干"),
    ("数字员工小盒子插电即用", "花几百块小主机装上自动化工作台，放在办公室角落 7×24 跑老旧 ERP/千牛/金蝶，不占主力电脑"),
    ("垂直商机日报自动采编", "每天早 7 点数字员工自动逛 30 个网站去重筛选写日报，老板早起手机点一下「批准」直接推送给付费会员"),
]
idx = datetime.datetime.now().timetuple().tm_yday % len(angles)
angle_name, angle_desc = angles[idx]
cta = str(ctx.globals.get("REVENUE_OFFER_CTA") or "看主页/私信「自动化」领取免费本地工作台 + 今日商机早报试读")

# 拉取最近 3 条高分情报做真实素材背书
recent_rows = db.find_pool_rows("创收_商机与情报池", field_ident="stage", op="neq", value="已归档", limit=3)
recent_titles = [((r.get("runtime_value") or r.get("value") or {}).get("title") or "") for r in recent_rows]

pack = None
try:
    prompt = (
        f"请围绕主题「{angle_name}」（核心场景：{angle_desc}），结合近期真实热点 {recent_titles}，"
        "一次性产出 3 个国内高转化渠道的实操文案，严格返回 JSON：\n"
        "{\n"
        '  "xhs_title": "小红书爆款标题（20字内，带情绪/数字对比）",\n'
        '  "xhs_body": "350字小红书图文正文，口语化真实分享感，结尾自然带出CTA",\n'
        '  "video_script_30s": "30秒一镜到底演示短视频脚本（分0-5秒钩子、6-22秒手机电脑联动演示、23-30秒收口引导）",\n'
        '  "xianyu_title": "闲鱼30字内高搜索点击标题",\n'
        '  "xianyu_desc": "闲鱼详情微调版文案（突出1.9元7天体验卡 + 免费基础版 + 定制服务）"\n'
        "}"
    )
    res = ctx.ai.ask(prompt=prompt, system="你是精通小红书、抖音与闲鱼自然流量的独立开发者增长顾问，只输出合法 JSON。", expect_json=True, temperature=0.55)
    if isinstance(res, dict) and res.get("xhs_title"):
        pack = res
except Exception as exc:
    ctx.log(f"ℹ AI 模型暂不可用，使用内置高转化模板生成内容包：{exc}", "warn")

if not pack:
    pack = {
        "xhs_title": f"不用雇文员了！我用电脑搭了套{angle_name[:10]}",
        "xhs_body": f"以前每天重复点鼠标对账/查资料最烦人，最崩溃的是脚本跑到一半弹个验证码直接卡死。\n\n后来我用 Runfold 搭了一套本地数字员工：\n1️⃣ {angle_desc}\n2️⃣ 后台定时自己跑，数据自动沉淀到多维表格里\n3️⃣ 真正遇到要拍板或验证码，直接推我手机，点两下授权就继续跑完！\n\n基础本地版完全免费，{cta}",
        "video_script_30s": f"【0-5秒】镜头拍电脑自己疯狂干活，配文：花30秒看一个不交社保的数字员工怎么替我打工。\n【6-22秒】触发异常暂停 → 手机弹出通知 → 12ms 手机划一下点交还 → 电脑继续自动跑完并出报表。\n【23-30秒】{cta}",
        "xianyu_title": f"Win电脑自动干活数字员工 遇验证码手机12ms远程接管 1.9体验",
        "xianyu_desc": f"支持 Windows 桌面软件+网页自动录制、多维表格循环、定时运行！最大亮点：遇到验证码/审批不白跑，直接推送手机 30 秒处理完继续跑。\n基础版永久免费（runfold.top），拍 ¥1.9 解锁 7 天广州 200M 极速专线体验卡，也接各类自动化流程定制！",
    }

out_dir = DATA_DIR / "revenue_outputs" / "content_packs" / today
out_dir.mkdir(parents=True, exist_ok=True)
pack_md = (
    f"# 📣 多渠道引流内容包（{today} · 主题：{angle_name}）\n\n"
    f"## 1. 小红书图文\n**标题**：{pack['xhs_title']}\n\n{pack['xhs_body']}\n\n"
    f"## 2. 30秒实拍短视频脚本\n{pack['video_script_30s']}\n\n"
    f"## 3. 闲鱼商品刷新文案\n**标题**：{pack['xianyu_title']}\n\n{pack['xianyu_desc']}\n"
)
pack_file = out_dir / "growth_pack.md"
pack_file.write_text(pack_md, encoding="utf-8")

row = db.create_pool_row("创收_每日成品稿件池", {
    "issue_date": today,
    "product_type": "短视频分镜脚本",
    "title": f"[{angle_name}] {pack['xhs_title']}",
    "content_md": pack_md,
    "item_count": 3,
    "stage": "待老板审批",
    "output_file": str(pack_file),
}, status="available")

vars["growth_row_id"] = row["id"]
vars["growth_angle"] = angle_name
vars["growth_xhs_title"] = pack["xhs_title"]
vars["growth_pack_md"] = pack_md
vars["growth_pack_file"] = str(pack_file)
ctx.log(f"🎨 本期三渠道引流内容包已就绪（{angle_name}）：{pack_file}", "success")
'''

    wf03_step3_push = _WEBHOOK_HELPER_SNIPPET + r'''
from app.database import db

decision = str(vars.get("boss_growth_decision") or "")
if "批准" in decision and vars.get("boss_growth_decision_approved", True):
    db.patch_pool_row("创收_每日成品稿件池", vars["growth_row_id"], cells={"stage": "已批准分发"}, status="consumed")
    _send_webhook(
        "",
        "global_default",
        f"📣 本期引流内容包已批准：{vars.get('growth_xhs_title', '')}",
        f"{vars.get('growth_pack_md', '')}\n\n本地归档：{vars.get('growth_pack_file', '')}",
    )
    ctx.log("✅ 引流内容包已推送至飞书/企微/Bark，复制即可发布！", "success")
else:
    db.patch_pool_row("创收_每日成品稿件池", vars["growth_row_id"], cells={"stage": "仅存档待改"})
    ctx.log("⏸ 本期内容包已存档待老板微调。", "info")
'''

    # =========================================================================
    # 数字员工 04：订单审核与自动发卡履约（对接 hk.runfold.top）
    # =========================================================================
    wf04_step1_load_orders = r'''
import datetime
from app.database import db

# 支持两种触发方式：1）外部 Webhook 直接传参下单；2）从「创收_待发卡订单队列」拉取全部待发卡行
incoming_order_no = str(vars.get("order_no") or "").strip()
if incoming_order_no:
    sku = str(vars.get("sku") or "Pro月卡")
    sku_defaults = {
        "7天体验卡": ("pro", 7, 1, 1.9),
        "Pro月卡": ("pro", 30, 3, 25.0),
        "Pro年卡": ("pro", 365, 3, 198.0),
        "Ultra多机月卡": ("ultra", 30, 10, 59.0),
        "情报订阅月卡": ("intel_only", 30, 1, 99.0),
    }
    def_tier, def_days, def_devs, def_amt = sku_defaults.get(sku, ("pro", 30, 3, 25.0))
    if not db.find_pool_rows("创收_待发卡订单队列", field_ident="order_no", op="eq", value=incoming_order_no, limit=1):
        db.create_pool_row("创收_待发卡订单队列", {
            "order_no": incoming_order_no,
            "buyer_name": str(vars.get("buyer_name") or "新买家"),
            "contact": str(vars.get("contact") or ""),
            "sku": sku,
            "amount_rmb": float(vars.get("amount_rmb") or def_amt),
            "tier": str(vars.get("tier") or def_tier),
            "days": int(vars.get("days") or def_days),
            "max_devices": int(vars.get("max_devices") or def_devs),
            "license_code": "",
            "stage": "待发卡",
        }, status="available")

rows = db.find_pool_rows("创收_待发卡订单队列", field_ident="stage", op="eq", value="待发卡", limit=20)
pending = []
lines = []
total_amt = 0.0
for r in rows:
    c = r.get("runtime_value") or r.get("value") or {}
    amt = float(c.get("amount_rmb") or 0)
    total_amt += amt
    pending.append({"row_id": r["id"], **c})
    lines.append(f"• [{c.get('order_no')}] {c.get('buyer_name')} | {c.get('sku')} | ¥{amt:.1f} | {c.get('days')}天/{c.get('max_devices')}台")

vars["pending_orders"] = pending
vars["pending_order_count"] = len(pending)
vars["pending_order_summary"] = "\n".join(lines) if lines else "暂无待发卡订单"
vars["pending_total_rmb"] = round(total_amt, 2)
ctx.log(f"💳 扫描待发卡订单队列：共 {len(pending)} 笔待处理，合计 ¥{total_amt:.2f}", "info")
'''

    wf04_step3_fulfill = _WEBHOOK_HELPER_SNIPPET + r'''
import datetime, httpx
from app.database import db

decision = str(vars.get("boss_order_decision") or "")
orders = list(vars.get("pending_orders") or [])
admin_url = str(ctx.globals.get("REVENUE_RELAY_ADMIN_URL") or "https://hk.runfold.top").rstrip("/")
admin_secret = str(secrets.get("RUNFOLD_ADMIN_SECRET") or "").strip()

if "拒绝" in decision or not vars.get("boss_order_decision_approved", True):
    for od in orders:
        db.patch_pool_row("创收_待发卡订单队列", od["row_id"], cells={"stage": "已取消"}, status="consumed")
    ctx.log("🚫 老板已驳回本批订单，未生成任何卡密。", "warn")
else:
    only_register = "仅登记" in decision
    delivery_msgs = []
    for od in orders:
        tier = str(od.get("tier") or "pro").strip()
        days = int(od.get("days") or 30)
        max_devs = int(od.get("max_devices") or 3)
        amt = float(od.get("amount_rmb") or 0)
        buyer = str(od.get("buyer_name") or "买家")
        sku = str(od.get("sku") or "Pro月卡")
        order_no = str(od.get("order_no") or "")
        code = ""

        if not only_register and tier in ("pro", "ultra"):
            if not admin_secret:
                code = "[未配置RUNFOLD_ADMIN_SECRET-请先在系统变量保险箱录入]"
                ctx.log("⚠️ 系统保险箱尚未配置加密密钥 RUNFOLD_ADMIN_SECRET，跳过远程调香港机接口。", "warn")
            else:
                try:
                    with httpx.Client(timeout=15.0) as client:
                        resp = client.post(
                            f"{admin_url}/api/admin/licenses/generate",
                            headers={"X-Runfold-Admin-Key": admin_secret},
                            json={
                                "count": 1,
                                "tier": tier,
                                "days": days,
                                "max_devices": max_devs,
                                "note": f"{sku}-{buyer}-{order_no}"[:110],
                                "batch": f"auto-{datetime.datetime.now().strftime('%Y%m%d')}",
                            },
                        )
                        resp.raise_for_status()
                        data = resp.json()
                        codes = data.get("codes") or []
                        code = str(codes[0]) if codes else ""
                except Exception as exc:
                    code = f"[发卡接口异常:{str(exc)[:40]}]"
                    ctx.log(f"❌ 调用香港机发卡接口失败：{exc}", "error")

        expire_date = (datetime.datetime.now() + datetime.timedelta(days=days)).strftime("%Y-%m-%d")
        monthly_rmb = round(amt * 30.0 / max(1, days), 2)
        plan_map = {
            "intel_only": "情报月卡",
            "ultra": "Runfold_Ultra",
            "pro": "Runfold_Pro",
        }
        # 1. 更新订单队列
        db.patch_pool_row(
            "创收_待发卡订单队列",
            od["row_id"],
            cells={"license_code": code, "stage": "已发卡"},
            status="consumed",
        )
        # 2. 自动写入客户资产台账
        contact = str(od.get("contact") or "")
        is_webhook = contact.startswith("http://") or contact.startswith("https://")
        db.create_pool_row("创收_付费订阅与客户台账", {
            "customer_name": buyer,
            "plan": plan_map.get(tier, "Runfold_Pro"),
            "contact": contact,
            "push_webhook": contact if is_webhook else "",
            "push_type": "generic" if is_webhook else "none",
            "license_code": code,
            "expire_date": expire_date,
            "monthly_rmb": monthly_rmb,
            "active": True,
            "last_pushed": "",
            "note": f"订单 {order_no} · {sku} · 实付 ¥{amt:.2f}",
        }, status="available")

        if tier == "intel_only":
            delivery_msgs.append(f"【{buyer} · {sku}】已开通订阅，有效期至 {expire_date}。欢迎加入每日商机情报通道！")
        else:
            delivery_msgs.append(
                f"【{buyer} · {sku}】激活码：{code}\n"
                f"使用方式：前往 https://runfold.top 下载安装 → 打开「连接手机 → 输入卡密激活」即可解锁极速专线（{days}天/{max_devs}台电脑，首次激活才开始计时）。"
            )

    summary_text = "\n\n".join(delivery_msgs)
    _send_webhook("", "global_default", f"💰 已自动履约 {len(orders)} 笔订单（合计 ¥{vars.get('pending_total_rmb', 0)}）", summary_text)
    ctx.log(f"✅ {len(orders)} 笔订单已完成发卡并写入客户台账，发货话术已推至你的手机/群！", "success")
'''

    # =========================================================================
    # 数字员工 05：经营日报与会员续费自动提醒（老板总管）
    # =========================================================================
    wf05_step1_report = _WEBHOOK_HELPER_SNIPPET + r'''
import datetime, httpx
from pathlib import Path
from app.config import DATA_DIR
from app.database import db

today = datetime.datetime.now().strftime("%Y-%m-%d")
soon_3d = (datetime.datetime.now() + datetime.timedelta(days=3)).strftime("%Y-%m-%d")

intel_pool = db.get_pool("创收_商机与情报池", include_items=False) or {}
lead_pool = db.get_pool("创收_潜在客户与跟进池", include_items=False) or {}
order_pool = db.get_pool("创收_待发卡订单队列", include_items=False) or {}
subs_pool = db.get_pool("创收_付费订阅与客户台账", include_items=True) or {}

active_paid = 0
mrr = 0.0
expiring = []
for r in (subs_pool.get("items") or []):
    c = r.get("runtime_value") or r.get("value") or {}
    if not isinstance(c, dict) or c.get("active") is False:
        continue
    if str(c.get("plan") or "") == "内部预览":
        continue
    exp = str(c.get("expire_date") or "2099-12-31").strip()
    if exp >= today:
        active_paid += 1
        mrr += float(c.get("monthly_rmb") or 0)
        if exp <= soon_3d:
            expiring.append({"row_id": r["id"], **c})

# 可选：探测香港机未激活卡密库存
unused_keys_info = "未配置 RUNFOLD_ADMIN_SECRET（暂未远程查库存）"
low_stock = False
admin_url = str(ctx.globals.get("REVENUE_RELAY_ADMIN_URL") or "https://hk.runfold.top").rstrip("/")
admin_secret = str(secrets.get("RUNFOLD_ADMIN_SECRET") or "").strip()
if admin_secret:
    try:
        with httpx.Client(timeout=12.0) as client:
            resp = client.get(f"{admin_url}/api/admin/licenses", headers={"X-Runfold-Admin-Key": admin_secret})
            if resp.is_success:
                sm = (resp.json() or {}).get("summary") or {}
                unused = int(sm.get("unused") or 0)
                active_lic = int(sm.get("active") or 0)
                unused_keys_info = f"在期激活 {active_lic} 张 | 未售可用库存 {unused} 张"
                if unused < 5:
                    low_stock = True
    except Exception as exc:
        unused_keys_info = f"库存探测异常({str(exc)[:30]})"

report_lines = [
    f"# 📊 幕后老板每日经营简报（{today}）",
    f"- **在期付费客户**：{active_paid} 人",
    f"- **预计月经常性收入 (MRR)**：¥{mrr:.2f} / 月",
    f"- **香港中继卡密库存**：{unused_keys_info}",
    f"- **商机与情报池**：总计 {intel_pool.get('total_count', 0)} 条（待处理 {intel_pool.get('available_count', 0)} 条）",
    f"- **潜在客户雷达池**：总计 {lead_pool.get('total_count', 0)} 条（待跟进 {lead_pool.get('available_count', 0)} 条）",
    f"- **待发卡订单堆积**：{order_pool.get('available_count', 0)} 笔",
    f"- **3 天内即将到期客户**：{len(expiring)} 位",
]
if expiring:
    report_lines.append("\n### ⏰ 即将到期续费名单")
    for e in expiring:
        report_lines.append(f"- {e.get('customer_name')}（{e.get('plan')}，到期 {e.get('expire_date')}，联系：{e.get('contact')}）")

report_md = "\n".join(report_lines)
out_dir = DATA_DIR / "revenue_outputs"
out_dir.mkdir(parents=True, exist_ok=True)
(out_dir / "daily_ceo_report.md").write_text(report_md, encoding="utf-8")

_send_webhook("", "global_default", f"📊 老板经营日报 · MRR ¥{mrr:.0f} · 在期 {active_paid} 人", report_md)

vars["expiring_customers"] = expiring
vars["expiring_count"] = len(expiring)
vars["low_stock"] = low_stock
vars["need_boss_action"] = bool(expiring or low_stock)
vars["ceo_alert_summary"] = f"即将到期客户 {len(expiring)} 位；卡密库存状态：{unused_keys_info}"
ctx.log(f"📊 经营晚报已推送并落盘（MRR ¥{mrr:.2f}，即将到期 {len(expiring)} 人，低库存={low_stock}）", "success")
'''

    wf05_step3_exec_action = _WEBHOOK_HELPER_SNIPPET + r'''
import datetime, httpx

decision = str(vars.get("boss_ceo_decision") or "")
expiring = list(vars.get("expiring_customers") or [])
admin_url = str(ctx.globals.get("REVENUE_RELAY_ADMIN_URL") or "https://hk.runfold.top").rstrip("/")
admin_secret = str(secrets.get("RUNFOLD_ADMIN_SECRET") or "").strip()

if not vars.get("boss_ceo_decision_approved", True) or "不处理" in decision:
    ctx.log("今晚暂不执行续费或补卡操作。", "info")
elif "续费提醒" in decision:
    pushed = 0
    for e in expiring:
        msg = (
            f"你好 {e.get('customer_name')}，你订阅的「{e.get('plan')}」将于 {e.get('expire_date')} 到期。"
            f"为避免每日商机日报或高速专线中断，欢迎随时联系老客优惠续费！"
        )
        ok, _ = _send_webhook(e.get("push_webhook", ""), e.get("push_type", "none"), "⏰ 会员即将到期温馨提醒", msg)
        if ok:
            pushed += 1
    ctx.log(f"✅ 已向 {pushed}/{len(expiring)} 位配置了专属推送通道的到期客户发送续费提醒。", "success")
elif "补充" in decision:
    if not admin_secret:
        ctx.log("⚠️ 未配置 RUNFOLD_ADMIN_SECRET，无法自动向香港机补卡。", "warn")
    else:
        with httpx.Client(timeout=15.0) as client:
            r1 = client.post(
                f"{admin_url}/api/admin/licenses/generate",
                headers={"X-Runfold-Admin-Key": admin_secret},
                json={"count": 10, "tier": "pro", "days": 7, "max_devices": 1, "note": "自动补货-7天体验卡"},
            )
            r2 = client.post(
                f"{admin_url}/api/admin/licenses/generate",
                headers={"X-Runfold-Admin-Key": admin_secret},
                json={"count": 5, "tier": "pro", "days": 30, "max_devices": 3, "note": "自动补货-Pro月卡"},
            )
            c1 = (r1.json() or {}).get("codes") or [] if r1.is_success else []
            c2 = (r2.json() or {}).get("codes") or [] if r2.is_success else []
        body = "【7天体验卡 x10】\n" + "\n".join(c1) + "\n\n【Pro月卡 x5】\n" + "\n".join(c2)
        _send_webhook("", "global_default", "🔑 香港机已自动补卡（直接复制进闲鱼自动发货）", body)
        ctx.log(f"✅ 已自动补货体验卡 {len(c1)} 张 + 月卡 {len(c2)} 张，并推送至你的飞书/企微！", "success")
'''

    return [
        {
            "key": "rev_01_intel_factory",
            "schedule": {"name": "每日08:00 · 情报哨兵与AI日报生产", "cron_expr": "0 8 * * *"},
            "workflow": {
                "name": "创收01 · 情报哨兵与AI日报生产（工厂1）",
                "description": "工厂1核心产线：每日自动巡检公开信源 -> 去重入池 -> AI 筛选生成付费完整日报与小红书引流帖/封面 -> 推老板手机审批 -> 一键全自动推送全部在期付费会员。",
                "category": "数字员工创收",
                "tags": ["数字员工创收", "工厂1-情报订阅", "手机审批"],
                "mode": "steps",
                "variables": {"max_items_per_source": 8},
                "settings": _BG_SETTINGS,
                "steps": [
                    _step("r1_s1", "python_script", "📡 巡检情报信源池并自动去重入库", {"code": wf01_step1_collect}),
                    _step(
                        "r1_s2",
                        "condition_if",
                        "检查是否有新情报或待编排条目",
                        {"cond_type": "expr", "expression": "bool(vars.get('has_intel_work', False))"},
                        children=[
                            _step("r1_s3", "python_script", "✍️ AI 总编筛选打分并生成付费日报 + 小红书引流帖与封面", {"code": wf01_step2_ai_edit}),
                            _step(
                                "r1_s4",
                                "human_approval",
                                "📱 老板手机签字：审批今日日报与引流帖",
                                {
                                    "title": "📰 今日日报已出稿，请老板审批放行",
                                    "prompt": "主标题：{{today_issue_title}}\n引流帖：{{today_xhs_title}}\n\n精选条目：\n{{today_preview_titles}}\n\n点击下方选项后数字员工将自动执行分发：",
                                    "approval_type": "choice",
                                    "capture_mode": "none",
                                    "allow_takeover": False,
                                    "auto_type_desktop": False,
                                    "auto_click_point": False,
                                    "options": [
                                        "批准：推付费日报并备引流帖",
                                        "仅推付费日报（不生成公开引流）",
                                        "暂缓：等我电脑修改后再发",
                                    ],
                                    "save_to": "boss_intel_decision",
                                    "timeout_sec": 1200,
                                    "on_reject": "skip_remaining",
                                },
                            ),
                            _step("r1_s5", "python_script", "🚀 按审批结果自动推送在期付费会员并归档引流素材", {"code": wf01_step4_distribute}),
                        ],
                        else_children=[
                            _step("r1_e1", "log_message", "今日暂无新增情报，静默结束不打扰老板", {"message": "本轮情报哨兵未发现新增条目（{{source_stats_text}}），安静收工。", "level": "info"}),
                        ],
                    ),
                ],
            },
        },
        {
            "key": "rev_02_lead_hunter",
            "schedule": {"name": "每日10:30/14:30/18:30 · 全网痛点雷达与AI商机提案", "cron_expr": "30 10,14,18 * * *"},
            "workflow": {
                "name": "创收02 · 全网痛点雷达与AI商机提案（工厂2）",
                "description": "工厂2获客产线：定时扫描公开社区自动化/远控/外包真实痛点 -> 去重打分 -> AI 起草零广告味真诚方案 -> 推老板手机授权跟进（合规不群发、零封号风险）。",
                "category": "数字员工创收",
                "tags": ["数字员工创收", "工厂2-商机狩猎", "手机审批"],
                "mode": "steps",
                "variables": {
                    "pain_keywords": "自动化,RPA,影刀,脚本,远程控制,远程办公,录单,对账,批量,外包,代写,Claude,ComfyUI,MCP,定时,桌面,数据整理",
                },
                "settings": _BG_SETTINGS,
                "steps": [
                    _step("r2_s1", "python_script", "🎯 扫描公开社区筛选自动化与远控痛点线索", {"code": wf02_step1_hunt}),
                    _step(
                        "r2_s2",
                        "condition_if",
                        "检查是否捕获新商机线索",
                        {"cond_type": "expr", "expression": "int(vars.get('fresh_lead_count', 0)) > 0"},
                        children=[
                            _step("r2_s3", "python_script", "🧠 AI 评估成交意向、匹配报价并起草真诚回复包", {"code": wf02_step2_qualify}),
                            _step(
                                "r2_s4",
                                "human_approval",
                                "📱 老板手机拍板：确认本批高意向商机",
                                {
                                    "title": "🎯 新发现 {{fresh_lead_count}} 条潜在自动化商机",
                                    "prompt": "Top 商机一览：\n{{lead_brief_text}}\n\nAI 已写好零广告味回复草稿，请老板批示：",
                                    "approval_type": "choice",
                                    "capture_mode": "none",
                                    "allow_takeover": False,
                                    "auto_type_desktop": False,
                                    "auto_click_point": False,
                                    "options": [
                                        "批准跟进：推回复包到飞书/企微",
                                        "仅归档观察（暂不触达）",
                                        "忽略本批商机",
                                    ],
                                    "save_to": "boss_lead_decision",
                                    "timeout_sec": 1200,
                                    "on_reject": "skip_remaining",
                                },
                            ),
                            _step("r2_s5", "python_script", "📤 按老板批示推送回复包并更新线索池状态", {"code": wf02_step4_approve_action}),
                        ],
                        else_children=[
                            _step("r2_e1", "log_message", "本轮无新增痛点线索，静默结束", {"message": "本轮未发现未处理的新增痛点线索，不打扰老板。", "level": "info"}),
                        ],
                    ),
                ],
            },
        },
        {
            "key": "rev_03_growth_factory",
            "schedule": {"name": "每周一三五19:30 · 案例种草与闲鱼小红书引流工厂", "cron_expr": "30 19 * * 1,3,5"},
            "workflow": {
                "name": "创收03 · 案例种草与闲鱼小红书引流工厂",
                "description": "联合引流产线：轮换 4 大爆款钩子，结合最新热点自动产出小红书图文 + 30 秒实拍短视频脚本 + 闲鱼防限流微调文案，经手机批准后直推待发。",
                "category": "数字员工创收",
                "tags": ["数字员工创收", "内容引流", "手机审批"],
                "mode": "steps",
                "variables": {},
                "settings": _BG_SETTINGS,
                "steps": [
                    _step("r3_s1", "python_script", "🎨 轮换爆款主题自动产出三渠道引流内容包", {"code": wf03_step1_generate}),
                    _step(
                        "r3_s2",
                        "human_approval",
                        "📱 老板手机审核本期种草与闲鱼文案",
                        {
                            "title": "📣 本期引流内容包已出炉（{{growth_angle}}）",
                            "prompt": "小红书标题：{{growth_xhs_title}}\n已同步生成 30 秒实拍脚本 + 闲鱼刷新文案。\n是否批准推送到飞书/企微以便直接发布？",
                            "approval_type": "choice",
                            "capture_mode": "none",
                            "allow_takeover": False,
                            "auto_type_desktop": False,
                            "auto_click_point": False,
                            "options": ["批准：推送完整内容包到飞书/企微", "暂存本地，等我改完再发"],
                            "save_to": "boss_growth_decision",
                            "timeout_sec": 1200,
                            "on_reject": "skip_remaining",
                        },
                    ),
                    _step("r3_s3", "python_script", "📤 推送已批准引流包并归档稿件库", {"code": wf03_step3_push}),
                ],
            },
        },
        {
            "key": "rev_04_order_fulfill",
            "schedule": {"name": "每30分钟 · 巡检待发卡订单队列", "cron_expr": "0,30 * * * *"},
            "workflow": {
                "name": "创收04 · 订单审核与自动发卡履约（对接hk.runfold.top）",
                "description": "自动收银台：支持手机/电脑往「创收_待发卡订单队列」录单或 Webhook 触发 -> 老板手机一键授权 -> 自动调香港机生成真实卡密 + 自动登记客户台账 + 输出发货话术。",
                "category": "数字员工创收",
                "tags": ["数字员工创收", "工厂2-自动发卡", "Webhook"],
                "mode": "steps",
                "variables": {
                    "order_no": "",
                    "buyer_name": "",
                    "contact": "",
                    "sku": "Pro月卡",
                    "amount_rmb": 0,
                },
                "settings": _BG_SETTINGS,
                "steps": [
                    _step("r4_s1", "python_script", "💳 检查待发卡订单队列（兼容 Webhook 入单）", {"code": wf04_step1_load_orders}),
                    _step(
                        "r4_s2",
                        "condition_if",
                        "是否存在待履约订单",
                        {"cond_type": "expr", "expression": "int(vars.get('pending_order_count', 0)) > 0"},
                        children=[
                            _step(
                                "r4_s3",
                                "human_approval",
                                "📱 老板手机授权发卡（资金与卡密安全闸门）",
                                {
                                    "title": "💰 收到 {{pending_order_count}} 笔待发卡订单（合计 ¥{{pending_total_rmb}}）",
                                    "prompt": "{{pending_order_summary}}\n\n确认已收款后请点批准，数字员工将自动调香港机发卡并写入客户台账：",
                                    "approval_type": "choice",
                                    "capture_mode": "none",
                                    "allow_takeover": False,
                                    "auto_type_desktop": False,
                                    "auto_click_point": False,
                                    "options": [
                                        "批准发卡并入客户台账",
                                        "仅登记订阅（不调香港机发卡）",
                                        "拒绝/取消本批订单",
                                    ],
                                    "save_to": "boss_order_decision",
                                    "timeout_sec": 1200,
                                    "on_reject": "skip_remaining",
                                },
                            ),
                            _step("r4_s4", "python_script", "🔑 调香港机生成卡密、记入客户台账并推送发货话术", {"code": wf04_step3_fulfill}),
                        ],
                        else_children=[
                            _step("r4_e1", "log_message", "当前无待发卡订单，静默结束", {"message": "待发卡订单队列为空，安静收工。", "level": "info"}),
                        ],
                    ),
                ],
            },
        },
        {
            "key": "rev_05_ceo_ops",
            "schedule": {"name": "每日21:30 · 经营日报与会员续费自动提醒", "cron_expr": "30 21 * * *"},
            "workflow": {
                "name": "创收05 · 经营日报与会员续费自动提醒",
                "description": "数字总管：每日晚间自动汇总在期付费人数、预计 MRR、香港机卡密余量、3天内到期客户并推老板；遇到期客户或低库存时弹手机审批一键催续费或自动补卡。",
                "category": "数字员工创收",
                "tags": ["数字员工创收", "经营总管", "续费复利"],
                "mode": "steps",
                "variables": {},
                "settings": _BG_SETTINGS,
                "steps": [
                    _step("r5_s1", "python_script", "📊 汇总 MRR、库存与即将到期名单并推送经营晚报", {"code": wf05_step1_report}),
                    _step(
                        "r5_s2",
                        "condition_if",
                        "是否需要老板审批续费提醒或卡密补货",
                        {"cond_type": "expr", "expression": "bool(vars.get('need_boss_action', False))"},
                        children=[
                            _step(
                                "r5_s3",
                                "human_approval",
                                "📱 老板手机批示：续费催收 / 香港机补货",
                                {
                                    "title": "⏰ 经营总管请求批示",
                                    "prompt": "{{ceo_alert_summary}}\n\n请选择要让数字员工立刻执行的动作：",
                                    "approval_type": "choice",
                                    "capture_mode": "none",
                                    "allow_takeover": False,
                                    "auto_type_desktop": False,
                                    "auto_click_point": False,
                                    "options": [
                                        "批准：向到期客户发送续费提醒",
                                        "批准：向香港机补充10张体验卡+5张月卡",
                                        "今晚先不处理",
                                    ],
                                    "save_to": "boss_ceo_decision",
                                    "timeout_sec": 1200,
                                    "on_reject": "skip_remaining",
                                },
                            ),
                            _step("r5_s4", "python_script", "⚡ 执行老板批示的续费提醒或香港机补卡", {"code": wf05_step3_exec_action}),
                        ],
                        else_children=[
                            _step("r5_e1", "log_message", "无到期客户且库存充足，今晚无需老板批示", {"message": "经营指标平稳，无待处理续费或补卡告警。", "level": "success"}),
                        ],
                    ),
                ],
            },
        },
    ]


def build_default_variables() -> list[dict[str, Any]]:
    return [
        {
            "key": "REVENUE_NICHE",
            "value": "AI 自动化、数字员工与个人商业变现",
            "description": "工厂1每日情报日报与工厂3引流内容的主打垂直赛道（可随时改成政采/跨境/电商/财税等）",
            "is_secret": False,
        },
        {
            "key": "REVENUE_BRAND_NAME",
            "value": "Runfold 商机与自动化早报",
            "description": "对外发送日报与小红书封面显示的品牌名",
            "is_secret": False,
        },
        {
            "key": "REVENUE_OFFER_CTA",
            "value": "私信「早报」试读完整商机清单，或访问 runfold.top 免费领本地数字员工工作台",
            "description": "引流内容结尾的转化钩子话术",
            "is_secret": False,
        },
        {
            "key": "REVENUE_RELAY_ADMIN_URL",
            "value": "https://hk.runfold.top",
            "description": "香港发卡管理端根地址（搭配加密凭据 RUNFOLD_ADMIN_SECRET 使用）",
            "is_secret": False,
        },
    ]


def install_revenue_factory(*, force_update: bool = False, enable_schedules: bool = False) -> dict[str, Any]:
    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))

    from app.database import db
    from app.models import DataFieldCreate, DataPoolCreate, ScheduleCreate, WorkflowCreate, WorkflowSettings, WorkflowStep, WorkflowUpdate

    report: dict[str, Any] = {
        "pools_created": [],
        "pools_existing": [],
        "workflows_created": [],
        "workflows_updated": [],
        "workflows_existing": [],
        "schedules_created": [],
        "schedules_existing": [],
        "variables_created": [],
        "workflow_ids": {},
    }

    # 1. 创建全局非敏感运营变量（不覆盖用户已自定义的值）
    existing_vars = {v["key"] for v in db.list_variables(reveal_secrets=False)}
    for item in build_default_variables():
        if item["key"] not in existing_vars:
            db.upsert_variable(item["key"], item["value"], item["description"], item["is_secret"])
            report["variables_created"].append(item["key"])

    # 2. 创建 6 张多维数据池
    for spec in build_pool_specs():
        pname = spec["name"]
        if db.get_pool(pname, include_items=False):
            report["pools_existing"].append(pname)
            continue
        db.create_pool(
            DataPoolCreate(
                name=pname,
                description=spec["description"],
                mode=spec["mode"],
                fields=[DataFieldCreate(**f) for f in spec["fields"]],
                initial_items=spec["items"],
            )
        )
        report["pools_created"].append(pname)

    # 3. 创建/更新 5 条数字员工工作流
    existing_wfs = {w.name: w for w in db.list_workflows()}
    for item in build_workflow_specs():
        wf_spec = item["workflow"]
        wname = wf_spec["name"]
        steps_objs = [WorkflowStep(**s) for s in wf_spec["steps"]]
        settings_obj = WorkflowSettings(**wf_spec["settings"])

        if wname in existing_wfs:
            wf_obj = existing_wfs[wname]
            if force_update:
                wf_obj = db.update_workflow(
                    wf_obj.id,
                    WorkflowUpdate(
                        description=wf_spec["description"],
                        category=wf_spec["category"],
                        tags=wf_spec["tags"],
                        mode=wf_spec["mode"],
                        steps=steps_objs,
                        variables=wf_spec["variables"],
                        settings=settings_obj,
                    ),
                )
                report["workflows_updated"].append(wname)
            else:
                report["workflows_existing"].append(wname)
            report["workflow_ids"][item["key"]] = wf_obj.id
        else:
            created = db.create_workflow(
                WorkflowCreate(
                    name=wname,
                    description=wf_spec["description"],
                    category=wf_spec["category"],
                    tags=wf_spec["tags"],
                    mode=wf_spec["mode"],
                    steps=steps_objs,
                    variables=wf_spec["variables"],
                    settings=settings_obj,
                )
            )
            report["workflows_created"].append(wname)
            report["workflow_ids"][item["key"]] = created.id

    # 4. 创建 5 条配套定时计划（默认关闭，先手动验收；传 --enable-schedules 则自动开启）
    existing_sch = {(s.workflow_id, s.name) for s in db.list_schedules()}
    for item in build_workflow_specs():
        sch_spec = item["schedule"]
        wf_id = report["workflow_ids"][item["key"]]
        if (wf_id, sch_spec["name"]) in existing_sch:
            report["schedules_existing"].append(sch_spec["name"])
            continue
        db.create_schedule(
            ScheduleCreate(
                workflow_id=wf_id,
                name=sch_spec["name"],
                enabled=bool(enable_schedules),
                trigger_type="cron",
                cron_expr=sch_spec["cron_expr"],
                prevent_overlap=True,
                max_retries=0,
            )
        )
        report["schedules_created"].append(sch_spec["name"])

    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="部署 Runfold 双核幕后创收数字员工中心")
    parser.add_argument("--target", choices=["dev", "prod"], default="dev", help="目标数据库：dev=项目 data/，prod=安装版 %APPDATA%/AutoForgeStudio/data")
    parser.add_argument("--force-update", action="store_true", help="覆盖更新已存在的同名创收工作流")
    parser.add_argument("--enable-schedules", action="store_true", help="创建定时计划时默认设为启用（不加此参数则默认暂停，方便先手动试跑）")
    args = parser.parse_args()

    target_dir = _resolve_target_data_dir(args.target)
    if target_dir is not None:
        os.environ["AUTOFORGE_DATA_DIR"] = str(target_dir)

    result = install_revenue_factory(
        force_update=args.force_update,
        enable_schedules=args.enable_schedules,
    )
    print(f"目标数据目录: {os.environ.get('AUTOFORGE_DATA_DIR')}")
    print(f"新建数据池 ({len(result['pools_created'])}): {result['pools_created']}")
    if result["pools_existing"]:
        print(f"已存在数据池 ({len(result['pools_existing'])}): {result['pools_existing']}")
    print(f"新建工作流 ({len(result['workflows_created'])}): {result['workflows_created']}")
    if result["workflows_updated"]:
        print(f"更新工作流 ({len(result['workflows_updated'])}): {result['workflows_updated']}")
    if result["workflows_existing"]:
        print(f"已存在工作流 ({len(result['workflows_existing'])}): {result['workflows_existing']}")
    print(f"新建定时计划 ({len(result['schedules_created'])}): {result['schedules_created']}")
    if result["variables_created"]:
        print(f"初始化全局变量: {result['variables_created']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
