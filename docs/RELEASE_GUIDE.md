# Runfold 双端分轨道发版与自动更新操作指南

项目采用 **桌面端（Windows）与手机 App（Android）独立版本、独立打包、独立更新** 的发布模型。未改动的平台不会被重新构建，也不会被新的版本号覆盖。

---

## 一、发布轨道与标签约定

| 轨道 | 触发标签 | 同步的版本文件 | CI 产物 |
| --- | --- | --- | --- |
| Windows 桌面端 | `desktop-vX.Y.Z` | `backend/app/config.py`、`frontend/src/constants/release.ts` (`APP_VERSION`)、`frontend/package.json`、`packaging/AutoForgeSetup.iss`、`packaging/version_info.txt` | `Runfold-Setup-X.Y.Z.exe` + `latest.json` |
| Android App | `mobile-vX.Y.Z` | `mobile-app/package.json`、`frontend/src/constants/release.ts` (`MOBILE_APP_VERSION`) | `Runfold-Mobile-X.Y.Z.apk` + `latest.json` |
| 双端联合发布 | `vX.Y.Z` | 以上全部（两端使用同一版本号） | `.exe` + `.apk` + `latest.json` |

`latest.json` 现在按平台分区保存，各平台客户端只比较自己轨道的最新版本：

```json
{
  "schema": 2,
  "desktop": { "version": "2.26.0", "tag": "desktop-v2.26.0", "windows": { "filename": "Runfold-Setup-2.26.0.exe", "url": "...", "sha256": "...", "size_bytes": 0 } },
  "mobile":  { "version": "2.3.0",  "tag": "mobile-v2.3.0",  "android": { "filename": "Runfold-Mobile-2.3.0.apk", "url": "...", "sha256": "...", "size_bytes": 0 } },
  "windows": { "...": "兼容旧客户端，镜像 desktop.windows" },
  "android": { "...": "兼容旧客户端，镜像 mobile.android" }
}
```

单端发布时，CI 会先读取上一个 Release 中的 `latest.json`，只替换本次发布平台的区块，保留另一平台的最新产物，避免出现“发布桌面端后手机端提示错误版本”或下载链接失效。

---

## 二、发版前必检清单

1. **确认发布范围**：只改桌面端代码用 `desktop`，只改手机 App / 原生能力用 `mobile`，两端都要发用 `all`。共享的 `frontend/` 会被两端打包，仅改动 `frontend/` 时脚本会要求显式指定目标。
2. **敏感文件与测试缓存隔离**：`data/autoforge.db`、`.vault.key`、`packaging/.release.env`、`packaging/bin/` 与 `*.keystore` / `*.pfx` 已由 `.gitignore` 严格排除，切勿强制 `git add -f`。
3. **桌面端关键能力**：`scripts/build-runo.ps1 -Force` 编译 `runfold-runo.exe`；`packaging/autoforge.spec` 采集全部 `app.*` 子模块并由 `--self-test` 冻结自检。
4. **Android 关键能力**：`mobile-app/scripts/prepare-android.mjs` 注入权限、原生插件与版本号；发布构建必须配置持久签名 Keystore，保证老用户可覆盖安装。

---

## 三、分轨道发布命令

在项目根目录 PowerShell 执行（不传 `-Push` 先做本地门禁校验与提交打标，确认后再推远端）：

```powershell
# 仅发布桌面端（只跑前端 + 后端/Rust/桌面自检，不构建 APK）
.\scripts\release.ps1 -Target desktop -Version 2.26.0 -Notes "- 桌面端功能与稳定性更新"

# 仅发布手机 App（只跑前端校验，不跑桌面端后端门禁与 Windows 打包）
.\scripts\release.ps1 -Target mobile -Version 2.3.0 -Notes "- 手机 App 原生能力更新"

# 双端同版本联合发布
.\scripts\release.ps1 -Target all -Version 2.27.0 -Notes "- 双端同步发布"

# 不写 -Target 时进入 auto 模式：
# 仅 mobile-app/ 改动 -> mobile；仅 backend/packaging/runo-desktop/native-core 等改动 -> desktop；
# 跨端或仅有共享 frontend/ 改动时脚本会直接报错并要求显式指定，避免误发。
.\scripts\release.ps1 -Version 2.26.0
```

`release.ps1` 自动完成：
1. 只同步目标轨道对应的版本元数据；
2. 前端单测、严格 TypeScript 检查与 Vite 构建（两端都需要，手机端会内嵌前端产物）；
3. 桌面端额外执行 Rust 检查、后端全量单测、`verify_all.py` 与 `desktop_entry.py --self-test`；
4. 提交版本变更并创建对应轨道标签：`desktop-vX.Y.Z` / `mobile-vX.Y.Z` / `vX.Y.Z`；
5. 追加 `-Push` 后推送分支与标签，触发 GitHub Actions 仅构建对应平台。

### 手动触发（无标签场景）

在 GitHub Actions 页面运行 `Release Track (Desktop .exe / Android .apk)`，选择 `target`（`all` / `desktop` / `mobile`）与版本号。手动触发假定源码版本常量已经与输入版本一致。

### 本地构建桌面安装包

```powershell
.\packaging\build-windows.ps1 -Version 2.26.0
```

> 说明：若本地已放置 `packaging/bin/cloudflared.exe` 与 Inno Setup 6，该脚本会在 PyInstaller 构建后自动执行 `AutoForgeStudio.exe --self-test` 并打包 `dist-release/Runfold-Setup-<version>.exe`（未安装 Inno Setup 时自动输出便携压缩包）。

---

## 四、GitHub Actions 密钥与强签名配置

在仓库 **Settings → Secrets and variables → Actions** 中配置：

### 1. Android 发布签名（生产发布必须开启）

```powershell
keytool -genkey -v -keystore autoforge-release.keystore -alias autoforge -keyalg RSA -keysize 2048 -validity 10000
[Convert]::ToBase64String([IO.File]::ReadAllBytes("autoforge-release.keystore")) | Set-Clipboard
```

- **Secrets**：`ANDROID_KEYSTORE_BASE64`、`ANDROID_KEYSTORE_PASSWORD`、`ANDROID_KEY_ALIAS`、`ANDROID_KEY_PASSWORD`。
- **可选固定证书校验**：`ANDROID_SIGNING_SHA256`（填签名证书 SHA-256 指纹，冒号可省略），防止误用错误 Keystore。
- **企业发布门禁（Variables）**：`ANDROID_SIGNING_REQUIRED=true`。
  - 开启后缺少 Keystore 或仍使用 Android Debug 证书时，构建直接失败，不会再静默回退到 debug 签名。
  - Keystore 凭据只要配置了 Base64 但缺少密码、别名或密钥密码，构建也会立即失败。
- 校验步骤会强制使用 `apksigner verify` 校验签名，并将签名者 DN、SHA-256/SHA-1、校验方案、APK 哈希写入发布产物 `android.signing.json`。

### 2. Windows Authenticode 代码签名（生产发布必须开启）

- **Secrets**：`WINDOWS_CERT_PFX_BASE64`、`WINDOWS_CERT_PASSWORD`。
- **可选固定证书校验**：`WINDOWS_CERT_SHA1`（签名证书 SHA-1 指纹，空格/冒号可忽略），防止误用错误证书。
- **企业发布门禁（Variables）**：`WINDOWS_SIGNING_REQUIRED=true`。
  - 开启后如果缺少证书或找不到 `signtool.exe`，构建直接失败。
  - 只要配置了证书，签名或校验任意一步失败都会阻断发布。
- 签名覆盖 `AutoForgeStudio.exe`、`runfold-runo.exe` 和最终 `Runfold-Setup-*.exe`；使用 RFC3161 时间戳，并用 `Get-AuthenticodeSignature` 验证证书链、时间戳及可选的证书指纹，结果写入 `windows.signing.json`。
- 本地或 CI 复用脚本：[scripts/sign-windows.ps1](../scripts/sign-windows.ps1)。

### 3. 可选：官方云中继默认配置

- **Secrets**：`OFFICIAL_RELAY_URL`、`OFFICIAL_RELAY_SECRET`（源码留空，仅 CI 编译时注入）。

> 非生产分支/Fork 未配置签名时仍可回退到 debug 签名或未签名安装包以便测试；正式对外发布请在仓库 Variables 中开启 `ANDROID_SIGNING_REQUIRED` 与 `WINDOWS_SIGNING_REQUIRED`。

---

## 五、客户端更新检测与旧版兼容

- **桌面端**（`backend/app/core/updater.py`）：优先读取清单中的 `desktop` 分区；GitHub API 回退时会扫描 Release 列表，选取最新包含 Windows 安装包的版本；遇到仅含 `mobile` 分区的清单会跳过，不会误把手机版本当成桌面版本。
- **手机 App**（`frontend/src/utils/appUpdater.ts`）：使用 `MOBILE_APP_VERSION` 比较 `mobile` 分区；GitHub 回退扫描最新包含 `.apk` 的 Release，兼容 `mobile-v` 与旧版 `v` 标签。
- **旧客户端兼容**：清单顶层仍保留 `version` / `windows` / `android` 字段（镜像桌面端轨道），旧版客户端可继续收到桌面端更新；建议旧版手机 App 尽快升级到支持独立手机轨道的版本。
- **官网 / Edge `/api/latest`**：请直接透传 `latest.json` 内容（保留 `desktop` / `mobile` 分区），不要只挑出顶层版本号重新拼装；若必须兼容旧字段，请至少保留 `desktop.version` 与 `mobile.version`。

---

## 六、双端连接与升级验证

1. **局域网直连（零成本即开即用）**：手机与电脑同一 Wi-Fi → 电脑端右上角「连接手机」复制地址（如 `http://192.168.x.x:18765/mobile?pin=xxxxxx`）→ 手机端扫码或粘贴绑定即可。
2. **4G/5G 跨网穿透与桌面远控**：配置隧道或私有中继，并按 [远程桌面说明](REMOTE_DESKTOP.md) 核验画质与键盘控制通路。
