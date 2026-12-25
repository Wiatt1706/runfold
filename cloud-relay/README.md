# Runfold Cloud Relay Hub（多用户云端中继服务）

用于向多名分发用户提供 **零配置 4G/5G 手机直连 PC 服务**（类似向日葵 / RustDesk 的出站长连接中继原理），无需用户折腾路由器端口映射或临时隧道。

> **生产实现说明**：`go-relay/` 是唯一推荐且与 `deploy/docker-compose.*.yml` 一致的生产中继实现。根目录 `server.py` 仅保留作历史 Python 参考实现与本地单元测试夹具（测试环境无 Go 工具链时使用），请勿用于新部署。

## 一键 Docker 部署（云服务器 / VPS）

```bash
cd cloud-relay
docker compose up -d --build
```

配合 Nginx 反向代理开启 HTTPS/WSS（推荐绑定域名如 `relay.yourdomain.com`）。反向代理后请在容器环境中设置 `RUNFOLD_TRUSTED_PROXY_HOPS=1`（多级代理按实际层数配置），中继才会采信 `X-Forwarded-For` 中的客户端 IP；升级旧版中继后，缺少 `token_hash` 的历史设备记录默认会被拒绝绑定，如确需迁移期兼容可临时设置 `RUNFOLD_ALLOW_LEGACY_DEVICE_BIND=1`：

```nginx
server {
    listen 443 ssl http2;
    server_name relay.yourdomain.com;

    location / {
        proxy_pass http://127.0.0.1:18800;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_read_timeout 3600s;
    }
}
```

## 桌面端接入方式

1. 打开 PC 端 Runfold → **系统与凭据** → 填写「云端中继地址」例如：`wss://relay.yourdomain.com/ws/device`（本机测试可填 `ws://127.0.0.1:18800/ws/device`）。
2. 保存并点击 **连接云端中继**（或在「手机端扫码」弹窗一键启用）。
3. 每台电脑会自动生成唯一设备 ID（如 `pc_7a4f9b1c`），手机 App 扫码即可在任意 4G/5G 网络下绑定并操控多台电脑，且全程强制校对 PC 本机 6 位安全 PIN 口令。
