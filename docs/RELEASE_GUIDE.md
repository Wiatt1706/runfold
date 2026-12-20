# Runfold 双端发版与自动更新操作指南

本项目已打通 **「本地门禁验证 → 一键版本同步打标 → GitHub Actions 云端自动构建 Windows `.exe` & Android `.apk` → 官网自动直链 → PC 与手机自动弹窗升级」** 正式发版闭环。

---

## 一、正式发版前必检清单（Pre-Release Gate）

在推进版本号并打 tag 之前，务必先确认以下事项：

1. **版本同步范围**（`.\scripts\release.ps1` 会自动同步全部 6 处）：
   - `backend/app/config.py` (`APP_VERSION`)
   - `frontend/src/constants/release.ts` (`APP_VERSION`)
   - `frontend/package.json` (`version`)
   - `mobile-app/package.json` (`version`)
   - `packaging/AutoForgeSetup.iss` (`MyAppVersion`)
   - `packaging/version_info.txt` (`filevers` / `prodvers` / `FileVersion` / `ProductVersion`)
2. **敏感文件与测试缓存隔离**：
   - `data/autoforge.db`、`.vault.key`、`packaging/.release.env`、`packaging/bin/` 与 `*.keystore` / `*.pfx` 已由 `.gitignore` 严格排除，切勿强制 `git add -f`。
   - 提交前运行 `git status -s` 确认无临时附件目录（如 `.codex-attachments/`）误入暂存区。
3. **跨端关键能力就绪**：
   - Windows 安装版默认在浏览器打开工作台。构建机需有 Rust、Windows 链接工具和 WebView2。打包脚本先用 `scripts/build-runo.ps1 -Force` 编译，再将 `runfold-runo.exe` 及所需加载库放入 `_internal/bin/runo`。PyInstaller 完成后用隔离的本机服务检查隐藏窗口启动和首次裁剪。安装后验证默认快捷方式和双击托盘只打开网页，再通过托盘菜单和「Runfold - Runo 悬浮助手」快捷方式分别手动启动助手。
   - **Windows 桌面打包**：`packaging/autoforge.spec` 显式采集全部 `app.*` 子模块（含 `storage`、`engine`、`ai_abstractor`、`ai_optimizer`），并由 `AutoForgeStudio.exe --self-test` 冻结自检验证。
   - **Android 移动工作台**：`mobile-app/scripts/prepare-android.mjs` 已注入 `RECORD_AUDIO`、`MODIFY_AUDIO_SETTINGS`、`CAMERA` 与明文局域网访问权限，支持手机端 AI 语音指令与扫码配对。

---

## 二、一键检查与发版命令

在项目根目录 PowerShell 中执行（不传 `-Push` 可先仅做本地门禁校验与提交打标，确认无误后再推远端）：

```powershell
.\scripts\release.ps1 -Version 2.16.0 -Notes "- 统一模块化存储与量化执行内核`n- 新增 AI 语音双轨指令、录制抽象与瓶颈一键优化`n- 新增手机端 AI 远程总控与步骤量化指标面板"
```

`release.ps1` 将依次自动执行完整发版门禁：
1. 同步 6 处代码与安装程序版本元数据；
2. 前端单元测试 (`node --test`) + 严格 TypeScript 检查 (`tsc --noEmit --noUnusedLocals --noUnusedParameters`) + `pnpm run build`；
3. 在临时隔离 `AUTOFORGE_DATA_DIR` 中运行后端全量回归 (`unittest discover`)、`verify_all.py`（含语音/量化/审批/调试闭环）与 `desktop_entry.py --self-test`；
4. 若当前已关联 Git 远程仓库，自动提交并创建 Annotated Tag；追加 `-Push` 即可触发云端 CI 正式发版。

### 如需本地产出 Windows 正式安装包（含 PyInstaller 打包与自检）

```powershell
.\packaging\build-windows.ps1 -Version 2.16.0
```
> 说明：若本地已放置 `packaging/bin/cloudflared.exe` 与 Inno Setup 6，该脚本会在 PyInstaller 构建后自动执行 `AutoForgeStudio.exe --self-test` 并打包 `dist-release/Runfold-Setup-<version>.exe`（未安装 Inno Setup 时自动输出便携压缩包）。

---

## 三、GitHub Actions 密钥与持久签名配置

在仓库 **Settings → Secrets and variables → Actions** 中按需配置：

1. **Android 持久覆盖签名**（推荐配置，确保老用户每次弹窗升级可以直接覆盖安装而不提示签名冲突）：
   ```powershell
   keytool -genkey -v -keystore autoforge-release.keystore -alias autoforge -keyalg RSA -keysize 2048 -validity 10000
   [Convert]::ToBase64String([IO.File]::ReadAllBytes("autoforge-release.keystore")) | Set-Clipboard
   ```
   对应 Secrets：`ANDROID_KEYSTORE_BASE64`、`ANDROID_KEYSTORE_PASSWORD`、`ANDROID_KEY_ALIAS`（`autoforge`）、`ANDROID_KEY_PASSWORD`。
2. **可选：Windows 代码签名证书**：`WINDOWS_CERT_PFX_BASE64`、`WINDOWS_CERT_PASSWORD`。
3. **可选：官方云中继默认配置**：`OFFICIAL_RELAY_URL`、`OFFICIAL_RELAY_SECRET`（源码留空，仅 CI 编译时注入）。

---

## 四、双端连接与升级验证

1. **局域网直连（零成本即开即用）**：手机与电脑同一 Wi-Fi → 电脑端右上角「连接手机」复制地址（如 `http://192.168.x.x:18765/mobile?pin=xxxxxx`）→ 手机端扫码或粘贴绑定即可。
2. **4G/5G 跨网穿透与桌面远控**：配置隧道或私有中继，并按 [远程桌面说明](REMOTE_DESKTOP.md) 核验画质与键盘控制通路。
