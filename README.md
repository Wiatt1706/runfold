# Runfold — 桌面与网页自动化 · Jarvis 混合实时数字员工工作台

Runfold 将**统一对话与连续语音入口**、**L0–L2 四车道智能路由**、**可追溯 Python 流程与多维数据池**、**内置 MCP Server** 以及**可选 Rust 原生感知/控制底座（`native-core`）**融为一体：支持录制与编写 Windows 桌面及 Playwright 网页操作、静态预演、异常手机接管与全屏远程控制，详见[手机配对、远程桌面与流程协助](./docs/REMOTE_DESKTOP.md)。

## 核心技术与架构亮点

- **统一聊天 + 实时语音入口（Chat / Live Voice / `Alt+Space` / HUD）**：桌面主台、手机 PWA、`Alt+Space` 极速悬浮语音胶囊（`/?spotlight=1`）以及轻量 Web Runtime HUD（`/?hud=1`，支持 `RUNFOLD_WEB_HUD=1` 无边框唤醒）共享同一套意图引擎；`/ws/voice` 同时支持本地 VAD（Pragmatic）与 **OpenAI Realtime / Gemini Live** 全双工流，自带浏览器 TTS / 原生音频下行播放与打断毫秒截停。
- **L0–L2 四车道混合路由（务实零浪费 + 实时响应）**：`L0` 急停与上下文直出 `<5 ms`；`L1` 本地确定性动作与预演零 Token 执行；`L1.5` 可选快决策模型分流；`L2` 调用 `ArchitectToolkit` / ReAct / 多模态流自动构建可编辑流程、消费型/周期性数据池与定时任务，跨对话记忆规则（`assistant_memories`）严禁持久化密钥。
- **Rust 原生底座 `native-core` + 纯 Python 无缝回退**：通过 `SensoryMotorProvider` 抽象自动挂载 [native-core](./native-core/README.md)（`runfold_native` PyO3 ABI3 扩展），包含 DXGI 屏幕脏帧差与 64-bit dHash、单次遍历 UIA 静默控件操作、无 GIL `WH_KEYBOARD_LL` / `WH_MOUSE_LL` 急停钩子及 PCM16 VAD 采集；未编译扩展或设置 `RUNFOLD_DISABLE_NATIVE=1` 时自动回退纯 Python 引擎。
- **内置 MCP Server（JSON-RPC 2.0）**：支持 `python -m app.core.mcp_server`（可加 `--read-only`）通过 `stdio` 或受 PIN 保护的 `POST /api/mcp` 接入 Claude Code、Cursor、Antigravity 等外部智能体，统一复用工作流、数据池、预演、桌面观察与安全执行能力。
- **全流程工程化可靠性**：支持流程版本发布回退、可靠逐行消费（`consume_once`）、异常冻结现场与断点热修重试、以及无外部后端依赖即可运行的隔离单测与 Playwright 浏览器回归。

## 用 AI 预演已保存的流程

在流程编辑器选择「更多 → AI 编排」，发送「预演当前流程」。工作台会在本地列出循环上限、表格读写、设备操作和人工协助等潜在影响。预演不执行流程，不消耗表行，也不包含未保存的修改。单步运行和手机「保存并立即运行」会执行真实操作。

参阅[核心重组评审与实施路线](docs/CORE_RESTRUCTURING.md)，了解 AI 节点的权限、经验回放条件、手机接管、性能基准和下一阶段计划。

## 让定时流程逐行确认结果

在「循环 → 遍历数据池」中选择一次性使用的表，打开默认关闭的「可靠消费」。每轮正常完成才标记已使用。中途断开时，可在桌面或手机数据池核对外部结果。定时管理的「触发记录」会显示计划是否被接纳、跳过或错过，以及对应运行的状态。

参阅[可靠消费与定时恢复](docs/RELIABLE_EXECUTION.md)，了解哪些任务会在重启后继续、何时可以重新开放一行，以及如何用测试表演练。

## 把已验证的流程交给定时计划

在流程编辑器打开「更多 → 发布与版本」，发布当前流程及它调用的子流程。在定时管理为计划选择版本，继续编辑草稿不会改变已固定的计划。需要回退时直接把计划切回旧版。已有计划默认保持原来的绑定方式。

在「发布与版本 → 运行效果」选择另一版，比较完成率、耗时、Token、远程接管及可靠消费的处理结果。录制后的「AI 清洗抽象」与「AI 按指标优化」会先展示修改建议，确认后才应用。详见[流程发布、定时绑定与 AI 修改预览](docs/WORKFLOW_VERSIONS.md)。

## 两种极简启动方式

### 方式 1：普通用户（推荐 · 开箱即用官方云中继）
直接前往官网下载 Windows 一键安装包（`.exe`）与 Android 移动工作台（`.apk`），**无需安装 Python 或任何环境，内置官方低延迟云中继（香港信令 + 广州媒体加速）**：
- 官方网站：https://runfold.top
- GitHub Releases：https://github.com/Wiatt1706/runfold/releases

### 方式 2：源码运行与开源自部署（兼容 Python 3.10 ~ 3.14+）
> **Open-Core 说明**：公开源码仓库**不包含**官方商业云中继密钥。直接从源码编译/启动时，所有本地自动化、AI 对话编排、多维数据池与**局域网手机远控**均可免费完整使用；如需跨网云中继，可按 [`cloud-relay/`](./cloud-relay/) 文档部署你自己的私有中继并在设置中填入地址与密钥。官方免费体验与 Pro/Ultra 极速专线仅随官网 / GitHub Releases 正式签名安装包提供。

双击根目录 [`启动_Runfold.bat`](./启动_Runfold.bat) 或安装版快捷方式，在默认浏览器中打开网页工作台。已有服务时复用当前队列。需要 [Runo 悬浮助手](docs/RUNO.md) 时，右键托盘图标选择「打开 Runo 悬浮助手」。

源码运行需要 Python 3.10+（推荐 3.12）和 Node.js 18+（含 npm 和 npx，或另装 pnpm）。首次在 Windows 编译原生助手还需要 Rust、对应的链接工具和 WebView2。无法构建或启动原生壳时，会在浏览器中打开助手。脚本会初始化项目虚拟环境，检查前后端依赖，缺包时联网补装。未安装 pnpm 时通过 npx 调用指定版本的 pnpm。

在项目根目录的 PowerShell 中使用同一个入口：

| 操作 | 命令 |
| --- | --- |
| 打开网页工作台，复用已有服务 | `.\启动_Runfold.bat` 或 `.\启动_Runfold.bat studio` |
| 手动打开 Runo 悬浮助手 | `.\启动_Runfold.bat desktop` |
| 启动或重启开发环境并清缓存，打开网页工作台 | `.\启动_Runfold.bat start` |
| 只检查和补装依赖，不启动服务 | `.\启动_Runfold.bat setup` |
| 单独检查和补装前端或后端依赖 | `.\启动_Runfold.bat setup -FrontendOnly` 或 `.\启动_Runfold.bat setup -BackendOnly` |
| 重启开发环境 | `.\启动_Runfold.bat restart` |
| 停止开发环境 | `.\启动_Runfold.bat stop` |
| 自定义端口，不打开浏览器 | `.\启动_Runfold.bat start -Port 18767 -FrontendPort 5174 -NoBrowser` |
| 静态构建模式 | `.\启动_Runfold.bat static` |

自定义端口时，重启和停止也要传入同一组端口。启动器只管理本项目登记的开发进程，遇到其他程序占用端口会退出。首次从旧脚本迁移或切换到静态、托盘模式前，请先停止占用相同端口的服务。日志和进程记录位于 `.runfold/`，运行中请保留该目录。

- **操控向日葵 / 管理员软件**：右键 [`启动_Runfold.bat`](./启动_Runfold.bat) →「以管理员身份运行」（或命令行运行 `启动_Runfold.bat admin`）
- 启动后端后，Windows 通知区域会出现 Runfold 图标，可能收在任务栏右侧的「显示隐藏的图标」中。双击打开网页工作台，右键可打开 Runo、调试工具箱或退出后台服务。开发模式下，退出后台服务会同时停止后端文件监听，前端 Vite 仍可用 `启动_Runfold.bat stop` 停止。
- **静默托盘运行**：命令行运行 `启动_Runfold.bat tray -NoBrowser`

> **全局紧急停止热键**：任意任务运行中，按键盘 **`F12`**（或 **`Ctrl+Shift+F12`**）即可毫秒级强停所有操作。

## 工作台入口与开发模式

Windows 上可用 `./scripts/runo.ps1 -Local` 启动 [Runo 单窗口助手](docs/RUNO.md)。首次编译需要 Rust 和 WebView2。本地体验使用独立数据目录和 18767 端口，去掉 `-Local` 可连接项目工作台。

桌面工作台和移动工作台共用 `frontend/index.html`。React 在 `src/main.tsx` 挂载一次，由 `src/App.tsx` 按路由加载桌面或手机模块。手机端的设备选择、访问口令和中继地址由 `src/api/connection.ts` 管理。桌面使用当前服务。

| 运行方式 | 工作台 | 极速胶囊 / 监控 HUD | 移动工作台 |
| --- | --- | --- | --- |
| 双击启动脚本 | http://127.0.0.1:18766/ | `/?spotlight=1` · `/?hud=1` | 同端口的 `/mobile` |
| `启动_Runfold.bat start` | http://127.0.0.1:5173/ | `/?spotlight=1` · `/?hud=1` | 本机预览 `/mobile` |
| Windows 安装版 | http://127.0.0.1:18765/ | `Alt+Space` 呼出胶囊 | 同端口的 `/mobile` |
| `启动_Runfold.bat static` | http://127.0.0.1:18766/ | `/?spotlight=1` · `/?hud=1` | 同端口的 `/mobile` |

保存 React 或 CSS 文件后，Vite 会热更新页面。修改后端 Python 文件时，Uvicorn 会重载工作进程，运行中的自动化任务和连接可能中断。调试长任务时可用 `restart -NoReload` 暂停后端重载，之后用 `restart` 恢复。

开发模式下本机访问工作台会跳转到 Vite，API、WebSocket 和媒体仍由后端处理。原生助手、局域网手机和中继读取后端提供的静态页面。使用 `start` 或 `restart` 清理缓存、重新构建和重启开发服务。手机扫码请使用工作台生成的地址。

## 异常暂停与手机远程接管

在「流程工坊 → 设置 → 异常与人工接管」添加网页或桌面异常条件。选中提交、保存等关键动作，在步骤属性里开启「执行后检查完成条件」。发生异常时手机可接管，交还后由电脑复查。

在电脑本机打开「连接手机」，默认跨网，按需调整主动控制和键盘权限后生成连接二维码。用 Runfold 移动工作台扫一次即可绑定。点击「主动控制」全屏操作 Windows 主屏幕，或在「待我协助」中接管流程。电脑端能随时调整权限、断开或撤销。跨网可使用加密兼容通道，配置就近的 TURN 可提升视频帧率。

详见[远程桌面使用、网络配置与测试](docs/REMOTE_DESKTOP.md)。

## 在步骤编辑器里减少等待

- **精简等待**会统计循环和分支内能调整的停顿。选择「合并固定等待」把时长合入下一动作的执行前停顿，保留原有延迟。选择「改用智能等待」会把符合条件、至少 800 毫秒的固定等待改为按就绪条件继续。两种批量操作都可以撤销。
- **智能等待**优先检查指定的就绪文字。建议框选小区域，使用详情加载完成后才出现的文字。未指定文字时，执行器会检查目标窗口或录制的点击图像。控件、找图、找字和网页元素操作使用动作自身的查找超时。没有明确目标时才根据画面稳定性判断，静止的加载页也可能被判为稳定。
- **桌面列表**可在「处理规则」开启「点开后智能等待」。例如循环打开订单时，可以把就绪文字设为当前项的订单号变量，再框选详情页中的订单号区域。文字按包含关系匹配。旧列表保留固定等待，设为 0 可取消额外停顿。超时按步骤或列表项的错误策略处理，重要操作建议关闭「出错时跳过当前项」。
- **网页访问**请遵守平台授权与限额。在「流程工坊 → 设置 → 网页交互与访问保护」配置最小间隔、单次运行网页动作上限和网页停止提示词。间隔与上限默认为 0，提示词默认为空。遇到 HTTP 403、429 或匹配的页面提示，本次运行会停止，不自动重试。只在授权范围内使用，遇到未识别的验证请暂停并人工处理。

## 桌面列表与运行工具栏

在首页或流程工坊点击「新建流程」，搜索「虚拟机」，选择案例 07 并点击「使用此模板」。先配置可信目录、应用文件名、窗口和识别区域，验证单项处理后再增加数量。运行时可点步骤名定位，关闭「跟随」后可自由浏览其他步骤。悬浮条的「更多 → 精简」可减少遮挡，出错时自动展开。

详见[桌面列表、随机入口与条件采集操作说明](docs/WORKFLOW_EDITOR.md)。

## 目录结构（精简清晰）

[源码导航与回归命令](AGENTS.md)、[贡献指南](CONTRIBUTING.md) 与 [Rust 原生扩展说明](native-core/README.md) 按模块列出了开发、编译与隔离验证方式。

```text
runfold/
├── 启动_Runfold.bat    # 一键启动入口（自动适配 Python 3.10 ~ 3.14+）
├── backend/              # FastAPI 引擎、Win32/UIA 录制回放、MCP Server、语音与多模态路由
├── native-core/          # AGPL-3.0 Rust 原生核心（DXGI dHash、单次 UIA、低延迟钩子、VAD/音频）
├── frontend/             # React + shadcn/ui + Tailwind 桌面控制台、Spotlight 胶囊、Web HUD 与手机 PWA
├── mobile-app/           # Capacitor 手机原生外壳，复用 frontend/dist
├── cloud-relay/          # 跨网中继服务
├── packaging/            # PyInstaller & Inno Setup 打包配置
├── scripts/              # 启动脚本、CDP 浏览器脚本、自测与发布脚本
└── docs/                 # 架构重组、可靠执行、远程桌面与发布文档
```

## 开发者隔离验证与开源规范

本地测试默认通过临时 `AUTOFORGE_DATA_DIR` 隔离 SQLite 数据与密钥（详见 [CONTRIBUTING.md](CONTRIBUTING.md)）：

- **Rust 原生核**：在 `native-core/` 执行 `cargo fmt --check`、`cargo clippy --workspace --all-targets -- -D warnings`、`cargo test -p runfold-win32`；可选 `maturin develop --release` 注入 `backend/.venv`。
- **后端回归**：隔离目录运行 `backend/.venv/Scripts/python.exe -m unittest discover -s . -p "test_*.py"`、`verify_all.py` 与 `desktop_entry.py --self-test`。
- **前端与真机浏览器**：在 `frontend/` 运行 `node --test --test-concurrency=1 tests/runtime.test.mjs tests/stepTree.test.mjs tests/chatStream.test.mjs`、`tsc --noEmit --noUnusedLocals --noUnusedParameters`、`vite build`，并在根目录用 `backend/.venv/Scripts/python.exe` 运行 `frontend/tests/studio_layout.py` 等 Chromium 回归。
- **许可证**：基于 [GNU AGPL-3.0](LICENSE) 开源（含 Open-Core 商标与官方中继声明）。
