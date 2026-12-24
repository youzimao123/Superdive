# Superdive

> 一个 Windows 优先的开源「准实时桌面 computer-use 智能体」实验项目。
> 目标：做出接近 OpenAI Skydive 体验的开源替代——持续看屏、随时接收指令、边看边操作。
>
> **当前状态：v0.1.0 MVP（含桌面窗口界面）。** 已经跑通「后台连续截屏采样 → 视觉模型规划 → 本机输入执行」的完整回路，并有一个参考 Open Skydive 的 Tkinter 窗口界面；真正的实时音视频流、语音输入、全双工交互还没做（见 [路线图](docs/ROADMAP.md)）。

## 现在能做什么

- **持续采样**：后台线程按 `--fps`（默认 2 帧/秒）截取主屏，只保留最新一帧，模型思考时画面也在持续更新。
- **规划**：把任务、最新截图（JPEG）、鼠标位置和最近动作历史发给任意 **OpenAI 兼容的视觉模型**（Chat Completions + `image_url`）。
- **动作**：模型每次返回一个 JSON 动作，支持 `click`、`double_click`、`move`、`type`、`key`、`launch`、`scroll`、`drag`、`wait`、`done`。`launch` 按开始菜单 `.lnk` 名称直接启动已安装软件（比如 `{"action":"launch","app":"WPS Office"}`），不再让模型去猜任务栏小图标。
- **坐标换算**：模型在缩略截图坐标里写坐标，执行时按比例换算到真实主屏（已处理 DPI 缩放）。
- **安全默认**：不加 `--live` 时只做**一步预览**，不会动鼠标键盘；`--live` 会先要你输入 `yes` 确认。
- **急停**：live 时连按两次 **Esc** 立即停；也有 `--max-steps`、`--max-seconds` 上限。
- **日志**：每一步的动作、结果、截图尺寸写进 `runs/<时间>/steps.jsonl`；截图默认不存盘，`--keep-frames` 才保存 JPEG。
- **离线可测**：自带 `mock` 规划器和本地 mock HTTP 服务，不填 API Key 也能验证整条链路。
- **桌面窗口界面**：`Superdive.exe` 是窗口程序（不是黑框）。左边品牌主视觉，右边有模型状态、任务输入框、「只预览，不操作」开关、大号启动按钮和运行记录。
- **屏幕顶部常驻小框**：启动后屏幕顶部会出现一条深色悬浮栏（参考 Open Skydive）：直接输入任务按回车即可开始；左边 `gpt-6.1-terra · 预览 ▾` 可点击在「预览 / 执行」间切换；「展开」打开主窗口，「退出」退出整个程序。任务运行时它就地显示状态和「停止 Esc×2」按钮；**预览结束后显示「仅预览·未执行：第 1 步…」和蓝色「执行任务」按钮**——点它才会切到真实执行（会先弹确认框）。live 完成后小框显示结果、「新任务 / 展开 / 退出」，并自动回到安全的预览模式（勾选「只预览，不操作」）。主窗口可以收起（或直接关掉窗口），小框仍留在屏幕顶部。
- **模型设置弹窗**：点「模型设置」可以填 Base URL / 模型名 / API Key（保存到本机 `.env`），也可以切回离线 mock。

## 快速开始

项目已带 `.venv`（基于本机 Python 3.11，复用已安装的 Pillow 和 httpx，无需联网安装）。

### 直接运行 Superdive.exe

项目根目录已经打包好 **窗口版 `Superdive.exe`**（PyInstaller 目录模式，exe 约 18 MB，配套的 `_internal` 文件夹约 105 MB；**这两个东西要放在一起**，启动约 1–2 秒）：

- **双击 `Superdive.exe`**：打开窗口界面。在任务框写一句任务，默认勾选「只预览，不操作」，点「开始预览（只看不动）」查看模型给出的下一步；确认靠谱后取消勾选，点红色「允许操作并开始」，并在确认框里同意真实操作。首次使用没有 Key 时可以直接用已选中的「离线演示模型（mock）」。
- 窗口里点「模型设置」可以填真实模型的 Base URL / 模型名 / API Key，也可以切回离线演示。
- **顶部小框**：屏幕最上方常驻，直接输入任务（回车）或点「预览」开始；点模型/模式标签可在预览与执行间切换；「展开」打开主窗口，「退出」结束程序。主窗口运行中会收起、结束后恢复（如果它原本是开着的）；顶部小框会显示当前步数、动作和停止按钮。**预览结果不是停住了**：它只显示建议的下一步，没有真的点击；按蓝色「执行任务」才会转去真实执行并请求确认。完成后点「新任务」回到输入框；live 结束后会自动回到预览模式。
- **更大的运行额度**：GUI 一次运行上限 **60 步 / 15 分钟**（之前是 12 步 / 2 分钟）；CLI 默认 **50 步 / 600 秒**。同时截图宽度从 1280 提到 **1920**，任务栏小图标看得更清楚。
- 点了真实执行确认框之后，Superdive 会等约 0.7 秒让确认框和界面彻底刷新消失，再截第一帧——避免模型把 Superdive 自己的确认框当成操作障碍。
- 主窗口右上角的「收起主窗口」或窗口关闭按钮只会隐藏主窗口，程序仍留在顶部小框；要退出请点小框上的「退出」。

重新打包窗口版：`.\build-gui-exe.cmd`（需要本机 PyInstaller，本机 `.venv` 已可用）。

> 命令行参数（`--task`、`--live`、`--capture-test` 等）属于下面的 CLI，不再由窗口版 `Superdive.exe` 解析；要用 CLI 请用 `run.cmd` 或 `.venv\Scripts\python.exe -m superdive`。

### 用 Python 直接运行（开发用）

```powershell
cd D:\Superdive

# 窗口界面（开发态）
.\.venv\Scripts\python.exe -m superdive.gui

# 1) CLI：验证截屏（会保存一张图到 runs\）
.\.venv\Scripts\python.exe -m superdive --capture-test

# 2) 预览：离线 mock 规划器，只显示下一步建议，不执行
.\.venv\Scripts\python.exe -m superdive --planner mock --task "打开记事本输入 hello"

# 3) 离线 live 演练：mock 只会 wait 和 done，不会真的输入
.\.venv\Scripts\python.exe -m superdive --planner mock --live --yes --task "演练"
```

也可以用 `run.cmd` 代替 `.venv\Scripts\python.exe -m superdive`，例如 `.\run.cmd --planner mock --task "测试"`。

### 接真实视觉模型

1. 最简单：打开 `Superdive.exe`，点右上「模型设置」，选「OpenAI 兼容视觉模型」，填 Base URL / 模型名 / API Key 后保存。它会把值写入本项目的 `.env`。
   也可以手动复制 `.env.example` 为 `.env`，填好：

```dotenv
SUPERDIVE_BASE_URL=https://你的端点/v1
SUPERDIVE_MODEL=支持图片输入的模型名
SUPERDIVE_API_KEY=你的APIKey
```

   `.env` 已列入 `.gitignore`，不要提交。也可以直接用环境变量。
2. 先用**预览**试：

```powershell
.\.venv\Scripts\python.exe -m superdive --task "打开记事本，输入 hello"
```

   它会调用一次模型，显示它建议的下一步，然后退出，**不会操作电脑**。
3. 确认模型和计划靠谱后，才用 **live**：

```powershell
.\.venv\Scripts\python.exe -m superdive --task "打开记事本，输入 hello" --live
```

   会要求输入 `yes` 确认。想不确认用 `--yes`。运行中**连按两次 Esc 急停**。

> 目前的端到端验证用的是本地 mock 模型；真实模型接线已经实现但尚未在这台机器上用真实 Key 跑过。模型必须支持 OpenAI 风格的图片输入。

## 常用参数

以下是 **CLI**（`run.cmd` / `.venv\Scripts\python.exe -m superdive`）的参数；窗口版直接在界面里操作。

| 参数 | 说明 |
|---|---|
| `--task "..."` | 任务文本 |
| `--planner openai\|mock` | 真实端点或离线假规划器 |
| `--live` | 真正执行动作（默认为只预览一步） |
| `--yes` | live 模式跳过确认 |
| `--fps 2` | 后台采样帧率，0.1–10 |
| `--max-width 1280` | 发给模型的截图最大宽度 |
| `--max-steps 50` / `--max-seconds 600` | live 模式的步数和时间上限（GUI 为 60 步 / 900 秒） |
| `--keep-frames` | 把发给模型的截图保存到 `runs/` |
| `--capture-test` | 只截屏检查采集是否正常 |

## 安全边界（重要）

- 默认只预览。`--live` 是**真实**移动鼠标和敲键盘，可能误点到任何东西，请全程在场。
- 当前只是实验性 MVP：**没有逐动作确认、没有语义级风险分类、不检测密码框、不检测敏感应用**。不要让它操作网银、付款、删除、私信、验证码等。
- 静态拦截了 `Win+R`、`Win+L`、`Ctrl+Alt+Delete`。模型 prompt 明确要求不输密码、不发送消息、不付款，但**不能把提示词当作安全边界**。
- 不使用管理员权限；无法操作以管理员身份运行的窗口，也无法通过 UAC 安全桌面。
- 截图会发给 `--base-url` 配置的模型服务商。默认只在内存里，不写盘、不上传到其他服务。
- 快捷键只是 `GetAsyncKeyState` 轮询；Esc 急停会在当前模型调用返回后生效。

## 架构

```text
┌────────────────────┐   最新 JPEG 帧   ┌──────────────────────┐
│ Capture thread     │ ───────────────▶ │ OpenAICompatible     │
│ ImageGrab @ 2 fps  │ ◀─────────────── │ Planner (视觉模型)    │
│ (只有最新一帧)      │   任务+历史+截图   └──────────┬───────────┘
└────────────────────┘                             │ 一个 JSON 动作
                                                    ▼
┌────────────────────┐   坐标换算        ┌──────────────────────┐
│ loop.py            │ ───────────────▶ │ WindowsExecutor      │
│ 预览 / live 状态机  │ ◀─────────────── │ SendInput / SetCursor │
│ 急停/步数/超时      │    执行结果        └──────────────────────┘
└────────────────────┘
```

目录：

- `superdive/capture.py` — DPI 感知、截屏、后台采样线程
- `superdive/actions.py` — 动作规范化、坐标换算、SendInput 执行
- `superdive/planner.py` — prompt、JSON 提取、OpenAI 兼容客户端、mock 规划器
- `superdive/loop.py` — 预览 / live 主循环
- `superdive/safety.py` — 快捷键拦截、Esc 急停
- `superdive/cli.py` — 命令行
- `superdive/gui.py` — Tkinter 窗口界面（主窗口、常驻顶部小框 `TopBar`、模型设置）
- `build-gui-exe.cmd` — 打包窗口版 `Superdive.exe`（onedir，项目根目录）
- `tools/mock_model_server.py` — 本地 mock 视觉模型（HTTP）
- `tools/input_selftest.py` — 真实鼠标/键盘输入自测
- `tools/gui_smoketest.py` — GUI 冒烟测试（预览、live mock、悬浮条、模型设置）
- `tests/` — 单元测试

## 已验证 / 未验证

**已验证（2026-12-23 / 2026-12-24，本机）：**

- 截屏：主屏 2560×1600 → 1280×800 JPEG（约 60 KB），鼠标位置读取正确。
- 离线 mock 预览：显示一步计划但不执行。
- 离线 mock live：`wait → done` 两步循环，日志与退出码正常。
- HTTP 路径：本地 mock 模型收到两次带 `image_url` 的请求，模型回复被解析并执行到 `done`。
- 真实输入自测：SendInput 点击自测窗口按钮成功；Unicode 输入 `hello Superdive 你好` 成功；`Ctrl+A` 全选后替换为 `hotkey works 快捷键正常` 成功。
- 19 个单元测试全部通过。
- GUI：主窗口正常渲染；`tools/gui_smoketest.py` 跑通离线 mock 预览、预览结果点「执行任务」转入 live（wait → done）、live 后自动回到预览模式、从小框输入框直接提交预览、小框 idle / running / result 三种状态截图和模型设置弹窗；打包后的窗口版 `Superdive.exe` 启动并正常显示主窗口和顶部小框。

**未验证 / 还没做：**

- 真实视觉模型端点的效果与成本（需你提供 Key）。
- 真实桌面任务（打开应用、点浏览器等）中的成功率。
- 多显示器、负坐标、不同 DPI 组合、管理员窗口。
- 连续视频流、语音输入、边说边做、全双工打断——这些是下阶段目标，见 [docs/ROADMAP.md](docs/ROADMAP.md)。

## 开发

```powershell
cd D:\Superdive
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe tools\input_selftest.py
.\.venv\Scripts\python.exe tools\gui_smoketest.py
```

License：待项目作者决定。
