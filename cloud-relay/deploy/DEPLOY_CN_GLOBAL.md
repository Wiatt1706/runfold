# Runfold 国内 + 出海双线云中继与 STUN/TURN 极速部署指南

本套件基于 **Go 高并发二进制中继 + coturn STUN/TURN + Caddy 自动 HTTPS**，专为低风险、高性价比的商业化冷启动设计：
- **免费用户也能顺畅用**：所有设备默认获发免费 STUN（75%–85% 跨网走零成本 WebRTC P2P 直连）；P2P 不通时免费送 1–2 GB 高速二进制流中继，超额平滑切入 `360 Kbps` **省流文字保底模式（绝不断连）**。
- **零 Base64 / 零 HTTP 轮询**：中继走独立二进制 WebSocket 隧道（省 33% 流量、消除队头阻塞）。
- **低成本冷启动**：国内 + 海外整套月固定底噪可控制在 **¥550–¥850/月**。

---

## 一、推荐低成本服务器选型

### 1. 国内节点（华东上海 / 华南广州，选 1–2 台起步）
- **配置**：阿里云 / 腾讯云 2C2G ECS，**网络选「按使用流量计费」，峰值带宽拉满 100 Mbps**（不花固定带宽费！）
- **省钱技巧**：叠加购买对应云厂商的**全地域共享流量包**，把出网流量单价从 ¥0.80/GB 压到 **¥0.45–¥0.55/GB**；同时在云控制台开启**公网 IPv6**（免费！极大提升 P2P 直连率）。
- **安全组放行端口**：
  - `TCP 80, 443`（Caddy HTTPS/WSS 证书与中继入口）
  - `UDP/TCP 3478`（STUN/TURN 信令端口）
  - `UDP 49152-65535`（WebRTC TURN 媒体转发端口）

### 2. 出海节点（欧美 + 亚太，月总成本 < ¥120）
- **欧美主节点**：Hetzner Cloud CX22（2C4G，德国法兰克福或美国美东，**€4.5/月，自带 20 TB 流量！**）
- **亚太节点**：新加坡 / 东京轻量应用服务器（\$5–\$10/月，自带 1–2 TB 流量）
- **可选全球兜底**：开启 Cloudflare Calls TURN（每月免费送 **1 TB** 全球 Anycast 中继流量，超额仅 \$0.05/GB）。

---

## 二、15 分钟一键启动（国内/海外通用）

在服务器上传 `cloud-relay/` 目录后执行：

```bash
cd cloud-relay/deploy
cp .env.example .env
# 编辑 .env，填入域名 RELAY_DOMAIN、公网 PUBLIC_IPV4 以及随机生成的密钥
nano .env

# 国内节点启动：
docker compose -f docker-compose.cn.yml up -d --build

# 或出海节点启动：
docker compose -f docker-compose.global.yml up -d --build
```

验证部署成功：

```bash
curl https://<你的域名>/health
curl https://<你的域名>/metrics
```

预期返回 `"status": "ok"` 与 `"service": "Runfold Cloud Relay Hub (Go)"`。

### 中控画布通过 9 位识别码连接手机

手机和电脑需要使用同一中继节点。识别码只在当前中继进程的 WebSocket 连接存续期间有效。反向代理应将 `/ws/device/`、`/api/resolve/` 和 `/d/` 转发到同一实例。

旧版 Go 中继允许手机在线，却未提供识别码查询接口。将更新后的 `cloud-relay/go-relay/` 目录同步到服务器，保留原有的 `.env` 和数据卷。在原部署目录选择与当前节点一致的命令，只重建中继服务。重启期间在线设备会短暂断开。

```bash
# 国内节点
docker compose -f docker-compose.cn.yml up -d --no-deps --build relay
# 海外节点
docker compose -f docker-compose.global.yml up -d --no-deps --build relay
```

手机重新上线后，在中控画布输入 9 位识别码并在手机上核对配对请求。若节点尚未升级或有多台在线设备使用相同号码，可将手机上的「中控画布连接地址」粘贴到同一个输入框，无需重置手机凭证。

---

## 三、成本监控与防爆账单设置

1. **实时观测中继流量**：定期抓取 `GET https://<你的域名>/metrics`（总中继出网字节数、在线设备数、活跃流数）与 `GET https://<你的域名>/api/devices/{device_id}/metrics`（单设备消耗与是否进入免费保底档）。
2. **云厂商账单告警**：在阿里云/腾讯云费用中心为共享流量包设置 **70% / 90% 余额短信告警**；设置单日公网出流量异常阈值告警。
3. **调优免费额度与保底档**：修改 `.env` 中的 `RUNFOLD_RELAY_FREE_QUOTA_MB`（国内建议 `1024`，海外建议 `2048`）与 `RUNFOLD_RELAY_FLOOR_KBPS`（默认 `360`），`docker compose up -d` 即刻生效。

---

## 四、闭源打包与性能增强建议（Windows 客户端）

1. **开启 DXGI 高速抓屏**：在打包环境中安装 `pip install dxcam`（MIT 协议，闭源安全），`remote_media.py` 会自动优先使用 DXGI Desktop Duplication，遇到特殊环境自动无缝降级回 `mss`。
2. **Nuitka 编译闭源保护**：后续正式商业版将核心引擎模块使用 Nuitka 编译为原生 `.pyd` 机器码，避免纯 PyInstaller `.pyc` 被轻易反编译；所有中继额度、多机权限与 AI 视觉调用由服务端动态验签放行。
3. **低成本官方代码签名**：推荐使用 **Azure Trusted Signing**（约 \$9.99/月），即可获得微软受信代码签名，消除 Windows SmartScreen 拦杀，大幅提升国内外下载安装转化率。
