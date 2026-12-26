# Superdive 路线图

目标：在 Windows 上独立运行的 **OpenAI Skydive 高保真复刻**——顶部常驻输入条、边看边做、随时打断改向、屏幕教学层；自有品牌与实现，不使用官方闭源服务或资源。

当前状态：**v0.7.0：M1 外壳；M2 流式/计时/延迟诊断；动作后稳定窗 + launch 优先 + launch 置前；M3 实时适配第一版（千问 Omni Realtime WebSocket、文字指令、屏幕帧、`computer_action` 工具调用；v0.4.0 加入可选单句语音输入与结果播报，默认关闭；v0.5.2 加入本地停顿断句 + 自动提交的连续语音对话，半双工轮次，默认关闭；v0.5.3 把 Chat 单次输出预算扩到 16384 token 并改进截断提示）。已用真实百炼 Key 实测：`打开豆包发你好` 7 步 20.0s 完成；修复了归一化坐标换算、每步静音前置、8 轮会话上限轮换、裸 JSON 回退、漏 `"y"` 坐标简写与有界格式重试；v0.3.3 加入画面变化检测、2 次无效重复停止、done 一次拒绝验证守卫；v0.3.4 加入实时 response.cancel 可打断（真实生成中取消 0.11s 退出）；v0.3.5 把越界坐标纳入一次纠正重试（要求模型改用 0–1000 归一化坐标重发，不猜图像像素）。**

## 已完成

### v0.1.0 MVP

- [x] 后台线程连续截屏采样（2 fps，只保留最新帧）
- [x] 最新帧 + 任务 + 动作历史 → OpenAI 兼容视觉模型
- [x] JSON 动作协议：click / double_click / move / type / key / launch / scroll / drag / wait / done
- [x] 截图坐标 → 真实主屏坐标换算（DPI 感知）
- [x] SendInput 真实鼠标/键盘执行（Unicode 输入、组合键、拖拽、滚轮）
- [x] `launch` 按开始菜单 `.lnk` 名称启动应用（WPS → WPS Office）
- [x] 两次 Esc 急停、60 步 / 15 分钟 GUI 上限
- [x] JSONL 步骤日志；截图默认不落盘，`--keep-frames` 可选保存
- [x] mock 规划器 + 本地 mock HTTP 模型，离线验证全链路
- [x] 27 个单元测试 + GUI 冒烟测试 + 真实输入自测

### v0.2.0「M1 外壳」（2026-12-24）

- [x] Skydive 式顶部圆角胶囊输入条（idle / 执行中 / 结果 三态）
- [x] 模式标签在「执行 / 预览」间切换；预览结果明确标记「仅预览·未执行」并提供「执行任务」
- [x] 一次性控制授权对话框（首次真实执行），之后默认直接执行；菜单可重置授权
- [x] Agent 自有箭头光标 + 观察框（透明、鼠标穿透的覆盖层）
- [x] 观察层 `WDA_EXCLUDEFROMCAPTURE`，不进入模型截图
- [x] 全局唤起快捷键（优先 `Ctrl+Shift+Space`，占用时退到 `Ctrl+Alt+Space`）
- [x] 系统托盘：打开主窗口、唤起小框、重置授权、退出
- [x] 单实例互斥（重复启动只唤现有小框）；日志目录毫秒后缀；授权期间防重复提交
- [x] 1920 宽截图；默认直接执行；去掉逐次确认
- [x] 麦克风入口（v0.4.0，默认关闭的可选语音输入）

### v0.2.1「M2 延迟切片」（2026-12-24，进行中）

- [x] SSE 流式读取 + 动作 JSON 完整即返回；非流式端点自动回退并记忆
- [x] HTTP 连接跨步骤复用
- [x] 每步 `model_seconds` / `step_seconds` / `planner_timing` 写入日志，主窗口显示 `[Xs]`
- [x] 历史从 6 条压到 4 条、`max_tokens` 260；prompt 要求更短 thought/摘要/等待
- [x] `tools/latency_probe.py` 做 1280/1920 × 流式/非流式真实耗时对比
- [x] 实测结论：该端点 TTFB ≈ 5s，降分辨率/流式/同端点其他 gpt 模型都无显著收益；保留 1920 宽
- [ ] 把每步约 5 秒 TTFB 真正压下去（更低延迟端点/模型、动作批处理/投机执行、或实时视频会话）

### v0.2.2 顶部输入框小修（2026-12-24）

- [x] 占位提示改为独立 overlay Label，不再作为 Entry 的真实文本；Entry 内容永远是用户输入且为白色
- [x] 已输入文字不会再被 `_placeholder_active` 误判为空而拒绝提交；清空后占位提示自动恢复
- [x] GUI 冒烟测试增加真实文本 / 占位隐藏 / 颜色回归检查

### v0.2.3 DeepSeek 兼容修复（2026-12-24）

- [x] 对 DeepSeek 官方端点自动发送 `thinking: {"type":"disabled"}`；其他端点不加该字段
- [x] `SUPERDIVE_THINKING=default` 可恢复思考模式；`SUPERDIVE_THINKING=disabled` 可给第三方 DeepSeek 代理关闭思考
- [x] 识别 `reasoning_content` 和 `finish_reason=length`：思考吃光额度时给出明确报错，不再只显示空流/半截 JSON
- [x] DeepSeek 实测：关闭思考后流式 1.67s / 同步 1.02s（1920 宽，单次预览），agent 7 步总约 13 秒

### v0.2.4 快速模型循环修复（2026-12-24）

- [x] 动作执行后、取下一张模型截图前，强制等待约 0.45 秒的 UI 稳定窗（`ScreenSampler.latest(not_before=...)`）
- [x] `run_task` 增加 `settle_seconds` 参数（默认 0.45；`wait` 仅额外 0.05、`move` 不等）
- [x] prompt 硬规则：打开/启动应用第一步必须 `launch`；不要按 Win 找开始菜单图标；若用开始菜单则直接输入应用名，不点小搜索框
- [x] DeepSeek `SUPERDIVE_THINKING=default` 时自动把 `max_tokens` 提至 2048，避免思考 token 截断 JSON
- [x] 单元测试新增“下一帧必须晚于动作后稳定时间”的检查；共 27 个测试通过

### v0.2.5 launch 窗口置前修复（2026-12-24）

- [x] `launch` 启动前快照可见顶层窗口；启动后轮询新窗口（最多约 5 秒），已运行应用则按窗口标题匹配
- [x] 找到目标窗口后恢复最小化、临时 TOPMOST→NOTOPMOST、AttachThreadInput + SetForegroundWindow + BringWindowToTop 激活，并返回是否成功聚焦
- [x] 失败时返回明确说明（找到但无法聚焦 / 暂无可见窗口），不再假装已经打开到前台
- [x] 实测：豆包窗口原本在 Edge 后面时，`launch 豆包` 后前台标题变成「豆包」；DeepSeek 下一动作从乱点“对话”变为合理点击输入框

### v0.2.6 火山方舟 / 豆包配置保护（2026-12-24）

- [x] 设置表单拦截 `console.*` 网页控制台 Base URL、带 `/chat/completions` 的 Base URL、含 `realtime` 的模型名，并给出正确示例
- [x] planner 请求前同样做这两项预检；3xx 重定向返回明确“Base URL 可能不是 API 地址”的提示
- [x] 火山方舟 `ark.*.volces.com` 与 DeepSeek 官方端点一样自动关闭思考模式，避免 `reasoning_content` 挤爆 `max_tokens`
- [x] 正确配置记录：`https://ark.cn-beijing.volces.com/api/v3`；模型需在方舟控制台开通（示例视觉模型 `doubao-seed-2-2-turbo-261215` / `doubao-seed-evolving`）
- [x] 实测当前账号的火山 Key 在正确 Ark `/models` 可用（HTTP 200，55 个目录模型），但上述两个视觉模型尚未开通（`ModelNotOpen`）；`Doubao-Seed-Realtime-1.0` 不在 Ark Chat 模型目录里

### v0.3.0 千问实时适配第一版（2026-12-24，实验性）

- [x] 新增 `superdive/realtime.py`：`QwenRealtimePlanner` 使用 DashScope SDK 2.1.7 的 `client.audio.realtime.connect`（有 workspace 走业务空间专属网关，无 workspace 走共享网关；`omni_v38` 协议）
- [x] 文字下指令：`conversation.item.create` + `input_text`；模型只输出 `text`，手动模式关闭 VAD
- [x] 屏幕帧：每步把截图重采样成 ≤1280 宽、base64 ≤256KB 的 JPEG，`input_image_buffer.append`；每次发图前发送 100ms 静音 PCM（真机验证：每次都需要，不是只在首次；不采集麦克风）
- [x] 工具调用：`computer_action` 单工具（OpenAI 风格嵌套 `type=function` schema），等待 `response.function_call_arguments.done` 与 `response.done`；只接受一个调用，解析失败/散文文本/多调用都报明确错误；裸 JSON 合法 action 可回退接受
- [x] 坐标换算：真实探针发现 qwen3.8-omni-flash-realtime 返回 0–1000 归一化坐标，planner 按原帧宽高换算（547,778 → 1050.24,933.6），越界坐标拒绝
- [x] 同一 WebSocket 会话内用 `function_call_output` 回传上一步真实结果，再发新帧、提交、请求下一步；`close()` 在 worker 结束时收尾
- [x] 8 轮会话上限处理：真机第 9 轮必现 `Turn queue overflow: capacity=8`，改为每 8 轮主动换新会话，把原任务和最近 6 步执行摘要作为新会话首条用户消息（真机 11 轮 wait→done 通过）
- [x] GUI 第三模式「千问实时音视频（Qwen Realtime，WebSocket）」+ 独立百炼 Key/业务空间/地域/模型字段；`.env` 记住 `SUPERDIVE_PLANNER=qwen_realtime`；CLI 支持 `--planner qwen_realtime`
- [x] 10 个 fake-session 单测：会话配置/工具 schema、静音先于图、工具结果回传、散文回复/非法 JSON/错误事件、截图压缩到协议限制内、归一化坐标与越界拒绝、8 轮后轮换并携带历史、裸 JSON 回退、漏 `"y"` 坐标简写修复
- [x] **真实百炼 Key 端到端验证**：`runs/20261224-163216`，任务「打开豆包发你好」，5 步 12.4s：launch 豆包 → click 输入框 → type 你好 → click 发送 → done；另截屏 `runs/state-after-live-success.jpg` 确认豆包中出现“你好”及回复。首步约 2.9–3.5s，第二步 TTFB 0.156s / 总 1.11s
- [x] v0.3.1：真实 GUI 运行 `gui-20261224-165506-122` 中，Qwen 第二步返回 `{"thought":"点击新建按钮","action":"click","x":305, 194}`（漏 `"y"` 键）；planner 已定向修复 `x/from_x/to_x` 紧凑坐标对并补回对应 y 键（单测验证 305,194 → 585.6,232.8 像素），其他非法 JSON 仍拒绝
- [x] v0.3.2：模型参数本地修复后仍不可用（非 JSON / 缺 call_id / 纯散文）时，在同一会话自动用 `function_call_output` 回错误或发纠正消息，再请求一次；只重试一次且不超过会话轮数上限，重试结果仍无效才报错。fake-session 单测覆盖“重试成功”和“重试耗尽”
- [x] v0.3.3 循环可靠性：每步比较前后帧（64×40 灰度缩略图，容忍 JPEG/时钟噪声），把 `screen changed/unchanged` 观察追加到上一步结果；相同状态改变动作连续 2 次无画面变化 → 以 `loop` 停止；最后一步状态动作画面没变时第一次 `done` 被拒一次要求 wait 验证。真实 `打开豆包发你好` 复测 7 步 20.0s 完成；46 个单测通过
- [x] v0.3.4 可打断：`run_task` 绑定 `stop_event` 到实时 planner；监听线程在停止时发 `response.cancel`；早于 `response.created` 则挂起取消请求，等 `response.created` 后再发，避免 `Cannot cancel response before response.created`；`response.canceled` / `response.done(status=cancelled)` 结束等待，循环报 `stopped` 而非模型失败。真实测试：生成中取消 0.11s 退出；过早取消约 1.8s 退出且无服务端错误。48 个单测通过
- [x] v0.4.3 主窗口去小字：删除品牌行、标题副说明、模型详情副行、模式说明、语音提示、页脚与启动日志提示；三个开关合并一行，只保留功能控件和运行记录区。61 个单测、ruff、GUI 冒烟和 Tk 截图检查通过
- [x] v0.4.2 界面可读性：主窗口去掉左侧星空主视觉与 `_make_hero`，改为居中单栏并按屏幕自适应；字号整体上调（标题 30、任务 20、日志 15、启动按钮 22、页脚 13）；顶部小框 1000×72、输入 17、按钮 14–15；模型设置弹窗 680×720 同步放大；提高占位符/页脚对比度。Tk 截图检查三种窗口无截断，61 个单测和 GUI 冒烟通过
- [x] v0.4.1 代码整理：删除无引用的模块常量和只写不读的实例状态；CLI 版本号改用 `__version__`；GUI 的千问实时模型/Key/业务空间/地域读取合并为 `RealtimeConfig.from_env()` 快照并由语音输入复用；加入 ruff 基础规则与 5 个配置/dotenv 单测。61 个单测通过
- [x] v0.4.0 可选语音：主窗口和顶栏可切换「语音输入」「语音播报结果」，默认关闭；麦克风录 16k WAV → `qwen3-asr-flash` → 文字写回任务框，先确认再开始；Windows SAPI 中文播报结果。真实麦录 WAV 与合成语音 ASR 已单独验证，56 个单测通过
- [x] v0.3.5 坐标越界纠正重试：真实 GUI 运行 `gui-20261224-182737-059` 第 33 步模型回原始 `x=1082.0`，被范围校验拦下；现在不直接终止，而是将其作为一次可重试错误把原参数与“必须用 0–1000 归一化、不能图像像素”的提示发回模型，要求同一步重发；仍越界才报错并带原始参数。49 个单测通过
- [x] 专属网关验证：使用业务空间 `ws-你的业务空间ID` 成功连上业务空间专属 WebSocket（`wss://ws-你的业务空间ID.cn-beijing.maas.aliyuncs.com/api-ws/v1/realtime`）；关掉轮换后，第 9 轮仍报 `Turn queue overflow: capacity=8`。**结论：8 轮上限与共享/专属网关无关，每 8 轮轮换继续保留**；不要按“换专属网关就能去掉轮换”来规划
- [ ] 连续推帧/流式多动作、边说边做、断线重连与取消；v0.4.0 已有可选单句语音输入/播报，当前仍是一步一等待

### v0.5.0 桌面界面

- [x] Qt 主窗口、共享任务草稿、悬浮条、任务示例、运行记录、语音开关、模型设置和控制授权。
- [x] 高分屏适配、黑色圆角 AI 指针、透明观察层和新版托盘图标。

### v0.5.1 失败可解释与早停

- [x] `ActionError` 携带 `kind` / `hint` / `target`（窗口标题、类名、PID、进程、是否管理员）/ `winerror`；窗口消息失败时优先识别管理员权限目标并给出明确操作建议。
- [x] 同类执行失败重复 2 次（中间成功的 wait/move 不重置计数）或自上次成功状态动作后累计失败 4 次返回 `stalled`；重复无效动作 2 次也停止；GUI/CLI 显示原因。
- [x] 每步日志新增 `error_details`，运行目录新增 `run.json`（任务、模型、预览模式、开始时间、版本）；Activity 运行记录显示失败建议。
- [x] 72 个单测通过（新增 4 项），ruff 与 Qt GUI 冒烟通过。

### v0.5.2 连续对话

- [x] 主窗口新增「连续对话」开关，和「语音输入」一起开启后点一次麦克风持续聆听；顶部条/主窗口显示「正在聆听…」，再点麦克风结束。
- [x] `UtteranceSegmenter`/`ContinuousListener`：16 kHz 单声道、360 ms 预录、约 0.8 秒静音断句、单句最长 28 秒；语音仍走本地断句 + `qwen3-asr-flash` 整句识别。
- [x] 识别完自动开始任务；一轮结束后（开播报时等播报结束）自动继续听，后一轮上下文带上前 4 轮的用户指令和结果摘要。任务运行时不收音，不做边说边做。
- [x] 停止/急停/「新任务」会结束对话；识别中结束对话会丢弃迟到的识别结果；首轮已有草稿则先执行草稿再进入连续对话。
- [x] 77 个单测通过（新增 5 项断句/连续对话单测），ruff 与 Qt GUI 冒烟通过；未做真人连续说话和真实 ASR 的端到端验收。

### v0.5.3 长文输出预算

- [x] Chat 规划器单次输出预算 `max_tokens` 默认从 260 提到 16384（DeepSeek 约可容纳 1 万字中文），支持 `.env` 的 `SUPERDIVE_MAX_TOKENS` 覆盖；本机 `.env` 已写入 16384。
- [x] 本机 `deepseek-flash` 端点接受 16384 上限；实测返回 538 字/387 token 且 `finish_reason=stop`，确认旧上限 260 会截断的 500 字级回复现在能完整返回。
- [x] 流式/同步响应遇到 `finish_reason=length/max_tokens` 且 JSON 没写完时，明确提示“回复太长被截断，可拆段或调大 `SUPERDIVE_MAX_TOKENS`”，不再只报 `no JSON object found`。
- [x] 79 个单测通过（新增 2 项输出预算/截断提示单测），ruff 与 Qt GUI 冒烟通过。

### v0.5.4 标题栏点击、空点早停与失败截图

- [x] `_WindowPointer` 用 `WM_NCHITTEST` 识别被操作窗口的标题栏空白处和可调整边框：单击激活窗口，双击标题栏最大化/还原；不再抛“虚拟鼠标不支持系统标题栏和窗口边框”。标题栏按钮（最小化/最大化/关闭）和滚动条仍保持原限制。
- [x] 新增点击专用防循环逻辑：相同点击连续两次后只有焦点框/光标闪烁之类的小变化，就按“可能点偏了”停止；整屏明显变化（如翻页）仍允许重复点击。
- [x] 失败时把带红圈点击位置的截图保存为运行目录的 `failure-*.png`，步骤日志写 `failure_screenshot`；`_finish` 的非成功状态额外保留 `final-*.png`。
- [x] 临时 Tk 窗口实测标题栏命中 `caption`、单击激活、双击最大化；83 个单测通过（新增 4 项），ruff 与 Qt GUI 冒烟通过。

### v0.5.5 Windows 设置真实鼠标兜底

- [x] 点击/滚动前识别现代窗口：`SystemSettings.exe`、`ApplicationFrameHost.exe`、`ApplicationFrameWindow`、`Windows.UI.Core.CoreWindow` 以及 `WinUI*` 窗口自动改用 SendInput 真实鼠标事件（会移动系统指针）；其他窗口继续使用 PostMessage 虚拟鼠标。
- [x] `launch("Windows Settings"/"设置")` 直接走 `ms-settings:`，不再误匹配 File Converter Settings；增加等待/查找真正的设置窗口并聚焦。
- [x] 点击结果附带 `via real mouse` / `via virtual mouse` 和目标进程/窗口类型，方便在日志里判断输入路径。
- [x] 真实 Windows 11 设置窗口实测：新代码成功打开设置；`_click(548, 435)` 返回 `via real mouse [SystemSettings.exe/ApplicationFrameWindow]`，点击“系统”后 UIA 内容切换为“系统组件 / 有效释放存储空间”等系统页；87 个单测通过（新增 4 项），ruff 与 GUI 冒烟通过。

### v0.5.6 通用虚拟点击失败后的真实鼠标兜底

- [x] 未识别为现代应用的普通窗口：同一位置连续两次虚拟点击都没有明显画面变化后，不再直接停止；调用 `execute_real_mouse` 用真实鼠标在同一位置重试一次，额外等待约 0.8 秒（`max(0.45, settle_seconds) + 0.35`）再判断结果。
- [x] 真实重试仍无明显变化则立即以 `loop` 停止并说明“虚拟鼠标和真实鼠标都已试过”，不会无限重试；运行记录用“重试”标记真实重试，步骤日志保留 `retry: true` 和 observation note。
- [x] `WindowsExecutor` 按顶层窗口句柄在本次任务内记住已需要真实鼠标的窗口；重试成功后该窗口后续点击/滚动直接用真实鼠标。Windows 设置/UWP/WinUI 白名单仍从第一次点击起直接真实鼠标；已是真实鼠标的点击不会再次触发兜底。
- [x] 新增 5 项单测：重试成功、重试失败停止、成功后记忆窗口且不再重试、正常虚拟点击有变化不触发真实鼠标、executor 记忆根窗口；共 92 项单测通过，ruff 通过。

### v0.6.0 透明讲解画板（自然融入普通对话）

- [x] 新增 `draw` 动作与 `superdive/board.py`：模型输出经过白名单校验的 SVG（`path`/`line`/`polyline`/`polygon`/`rect`/`circle`/`ellipse`/`text`/`tspan`/`g`），拒绝脚本、图片、外链、样式、渐变、实体声明和超量元素；可以同时给出 `note` 说明卡片、`title`、可选 `box` 位置和 `clear`。
- [x] `ObservationOverlay` 使用 QtSvg 将多层矢量板书画在透明置顶、点击穿透、模型截图不可见的观察层上；用深色圆角卡片显示自动换行的中文说明，自动收缩字号/截断过长文字并保持在屏幕内；`finish_session` 在任务结束后保留白板，`draw clear:true`/“新任务”清空。
- [x] 讲解不另设老师模式或快捷键：普通 Chat 提示词告诉模型在“讲一下/什么意思/标一下/画个图”时用 `draw`，可以圈公式、拉箭头、写分步说明、画坐标草图；`draw` 不发送任何键鼠输入、不移动系统指针、不改文献本体。普通任务动作照旧。
- [x] GUI 记录最近 4 轮“用户问题 + 屏幕说明框文字”，下一轮追问把上下文放在模型指令前面，界面仍显示用户原话；`draw clear` 或新任务会清空讲解历史。历史提示中省略大段 SVG，只保留说明与元素数量。
- [x] 新增 11 项单测（白名单/危险输入/渲染/多层保留/清空、draw 校验、键鼠零发送、历史精简、讲解上下文）；共 103 项全部通过，ruff 与 GUI 冒烟通过，并实际渲染示例板书的预览检查了圆圈、箭头、中文标签和说明卡片。
- [x] 真实 DeepSeek 视觉模型验证：对 1280×800 的合成质能方程页面发出“讲一下这个公式是什么意思，可以在屏幕上标注”，首步返回 `draw`（title “质能方程 E = mc²”、`note` 103 字、SVG 1659 字符，box 700,300,520），第二步 `done`；将返回的板书渲染回该页面检查：公式被圈出、蓝字符号说明在空白处、深色说明卡片可读；白板不会进入模型截图，也不改原页面。提示词收紧为默认一次画、少写正文上的标签、长解释放进卡片。
- [ ] 离线 mock 的示例讲解；手写笔画动画、交互式擦除、完整 LaTeX 排版和样式设置仍待做。

### v0.6.1 千问实时接入透明讲解画板

- [x] `QwenRealtimePlanner` 的 `computer_action` action enum 加入 `draw`，新增 `marks`、`note`、`title`、`box`、`clear` 工具字段；实时指令明确用 `marks` 而非 `svg`，坐标、半径、字号和卡片 `box` 都用 0–1000 归一化。
- [x] `board.draw_marks_to_svg` 支持 circle / ellipse / line / arrow / underline / box / text / pen 八类标注；圆的半径和字号按 y 轴单位换算以保持正圆；`_normalized_coords_to_frame` 同步换算 marks 与 `box`，越界坐标触发“归一化”纠正重试；生成的 SVG 继续走白名单和文字贴纸/描边。
- [x] 真实 `qwen3.8-omni-flash-realtime` 实测（1280×800 合成公式页，任务“讲一下这个公式是什么意思，可以在屏幕上标注”）：首轮 `draw`（title “质能方程 E=mc²”，note 60 字，SVG 1939 字符，换算后 box `[793.6, 144.0, 435.2]`），次轮 `done`；渲染检查显示 m 被圈出、E/m/c² 有箭头和彩色短标签、右上说明框可读，原正文未被遮挡。
- [x] 新增 4 项千问实时单测（marks/box 归一化换算、工具定义和提示、非法 marks、越界重试提示）；全量 107 项通过，ruff 与 GUI 冒烟通过。

### v0.7.0 连续任务与长上下文

- [x] 新增 `superdive/thread.py`：`TaskThread` 保留最初目标、最多 100 轮摘要；构建提示时最近 12 轮完整（每轮用户 ≤700、结果 ≤1000 字符，预算不足时从旧到新裁剪），更早轮次压成“任务总档案”，最新指令与原目标始终保留。
- [x] 当前动作历史从 4 提到 24 步（`RECENT_STEPS`、`OpenAICompatiblePlanner.history_limit` 默认 24），`compact_history` 去掉 SVG/限制超长输入与结果；按估算 token 预算约 16,000 先为步骤留上限再拼轮次，`TaskThread.prepare` 返回上下文与裁剪后的种子步骤。
- [x] `run_task(initial_history=...)` 把上一轮最近步骤交给规划器但不计入本轮 `max_steps`，也不继承上一轮循环守卫；Chat 续接带上下文+种子历史，千问实时只带线程摘要文本（不注入原始步骤）；Mock 不注入种子历史。
- [x] TopBar 新增「继续任务」按钮（保留线程，清空输入框后聚焦继续说）和更多菜单“新任务（清空连续上下文）”；原「新任务」按钮/`_new_task` 清空线程、白板和编辑框。`run.json` 记录 `thread_id/turn/continued`；任务预览/停止不追加轮次。
- [x] 统一替代白板专用 `_explanation_turns`：所有完成轮次（含讲解、连续语音）进入 TaskThread；`_finish` 保存线程并更新最近 24 步；连续语音和实时 `draw` 的说明卡片文本纳入轮次摘要。
- [x] 新增 7 项单测（线程 5、循环种子 1、GUI 续接 1）；共 114 项通过，ruff 与 GUI 冒烟通过；顶栏结果按钮实际截图确认「继续任务 / 新任务」可读。

## 下一步

### M2 实时循环（更接近官方速度）

- [x] 模型调用期间截图线程继续积累最新画面（沿用后台 2 fps 采样）
- [ ] 推理/动作批处理或投机执行：一次请求规划多个动作并按观察结果校正，减少模型往返次数
- [x] 实时模式当前响应取消（v0.3.4）：Stop / Esc×2 立即发 `response.cancel`，生成中实测 0.11s 退出
- [ ] Chat 请求取消、取消后带新指令改向/重规划（实时模式已可取消，但还没有新指令打断重来）
- [ ] 实时模式连续推帧（v0.3.4 仍是每步一帧一响应；已复用会话/轮换，连续推帧尚未实现）
- [ ] 帧间差异检测：画面没变时不重复调用模型
- [ ] 请求重试、失败恢复、成本/token 统计
- [ ] 真实模型评测：固定桌面任务集，记录成功率、步数、耗时

### M3 语音（用户明确可以后置）

- [x] 顶部条麦克风入口与倾听/停止状态（v0.4.0，同时主窗口有入口）
- [x] 手动录一句 → Qwen3-ASR-Flash → 写回任务框（v0.4.0，默认关闭）
- [x] 本地语音活动检测 + 停顿自动断句 + 自动提交（v0.5.2，半双工连续对话，整句 ASR，无临时字幕）
- [ ] 实时流式识别/临时字幕、边说边做/全双工打断；运行中语音追加指令
- [x] 可选结果播报（Windows SAPI，v0.4.0）；语音/文字随时切换；连续对话时播报结束才继续听
- [x] 接入支持实时音频/视频的模型端点骨架（千问 `qwen3.8-omni-flash-realtime`；v0.3.0 仅文字输入和屏幕帧；v0.4.0 语音走独立的单句 ASR/TTS 路径）

### M4 屏幕教学层

- [x] 圆出按钮/控件、文字气泡、简图/标注（v0.6.0：`draw` 动作 + 透明 SVG 画板 + 说明卡片，自然融入普通对话）
- [x] 不操作桌面的讲解：只画在 Superdive 的叠加层，不点击/输入/改文献
- [ ] 标注样式可调（背景/文字颜色）
- [x] 千问实时 `draw`（v0.6.1）
- [ ] 手写笔画动画、交互式擦除、完整 LaTeX 排版

### M5 稳定性与系统集成

- [ ] 多显示器、负坐标、不同 DPI、多窗口观察
- [ ] 真正不影响用户原生指针的 Agent 输入方案（Windows 上评估可行路径）
- [ ] 前台窗口聚焦/恢复、管理员窗口诊断
- [ ] 更完整的全局快捷键/托盘/开机启动/新手向导
- [ ] 安装包、自动更新

## 不做 / 明确边界

- 不绕过 UAC、锁屏、安全桌面。
- 不默认静默运行；屏幕采集必须有明确指示和急停入口。
- 不在没有用户授权的情况下实现支付、删除、群发等高风险动作；目前没有语义级风险分类，用户仍需在场。
- 不复制 OpenAI 的私有模型、账号/计费系统或专属资源；Superdive 是独立实现，只复刻可见交互体验。
