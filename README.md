# Superdive

**Windows 上的开源桌面智能体：用一句中文说清任务，它来看屏幕、动鼠标、敲键盘，替你操作桌面软件。**

适合做浏览器搜索、在 WPS / Word / 记事本里写内容、整理文件、查看下载文件夹这类「看着屏幕一步步点」的活。读到看不懂的公式或页面时，也可以直接说“讲一下这个公式”，它会用透明画板在屏幕上写字、画圈/箭头和简图，并弹出说明卡片，不改你的文档。项目还在早期，是公开测试版。

[下载已发布的 Windows v0.8.4](https://github.com/youzimao123/Superdive/releases/tag/v0.8.4) · [查看源码](https://github.com/youzimao123/Superdive) · [MIT 许可证](LICENSE)

![Superdive 主窗口](docs/screenshot.png)

![AI 在透明画板上讲解公式](docs/whiteboard-demo.jpg)

真实千问实时模型实测：读到屏幕上的质能方程后，圈出公式中的 m、用箭头和短标签说明每个符号，并弹出文字卡片；原文档内容没有改变。

## v0.8.0 · 做到一半也能改要求

**v0.8.1 热修复**：修正“窗口、焦点或目标区域已变化”的误报。同一窗口里页面加载、地址栏联想、悬停/焦点高亮等变化，程序会自己重新看屏并重新规划，不再频繁暂停打扰你；从 Superdive 输入框提交后第一次点击也曾被误判为焦点切换，这次一并修掉。只有前台窗口真的切换，或同一窗口连续多次仍不稳定时才会暂停。

**v0.8.2 防重复与意图显示**：检测到同一组 2–4 步操作来回重复 3 次（例如在 Edge 和 WPS 之间反复点击，或上下滚动），会立即停止并说明发生了什么；输入文字、按键、打开窗口等有进展的动作会打断这个计数。运行条现在先显示“想：<模型意图>”再显示具体动作，模型也被要求在中文任务里用中文写意图；自动重新观察时会显示“正在重新观察”，而不是看上去像真的点了。

**v0.8.3 修复 WPS 选区/焦点误判暂停**：在 WPS 里全选改写时，选中全文会让应用内部窗口或焦点句柄切换，旧检查把它误当成“切到别的应用”，导致 `Delete` 前反复暂停。现在同一应用内的窗口、面板、选区工具栏或焦点切换会先自动重新观察再继续；只有前台进程真的换成别的应用才暂停。

**v0.8.4 修复打开应用/滚动仍被旧焦点拦截**：v0.8.3 只修了点击与输入路径，`launch` 与 `scroll` 两个分支还留着旧的“必须和截图时焦点一致”检查，所以切换模型后第一步“打开 Edge”仍会弹“窗口或输入焦点已切换”。现在打开应用只受停止与安全规则约束；滚动、点击按坐标执行；只有输入文字和按键才核对输入焦点。

以下功能适用于 v0.8.4 窗口版。

| 想做什么 | 操作 |
|---|---|
| 暂停并改口 | 执行时点「改要求」，或按 `Ctrl+Shift+Space`。快捷键被占用时会换成 `Ctrl+Alt+Space`，实际组合见托盘菜单。 |
| 换个要求继续 | 看到「已暂停」后，输入“换成折线图，图例放右边”，按回车。主窗口用 `Ctrl+Enter`。 |
| 按原要求接着做 | 暂停时留空按回车。程序重新看屏幕，带着原目标和已完成的步骤重新规划。 |
| 停止本轮 | 执行时点「停止」或快速连按两次 `Esc`。暂停编辑时按一次 `Esc` 即可放弃草稿。不会自动重开麦克风或继续操作。 |
| 停止后再继续 | 第一轮也会保留进度。点「接着做」继续，点「改要求」修正指令，点「新任务」清空这次会话和画板。关闭程序后不保留进度。 |

改口前会先停止旧动作。已经输入的字、打开的窗口和其他已生效的操作不会自动撤销。输入过程中切换窗口或焦点，程序会暂停并提示检查。打开语音输入后，暂停时可以点麦克风录一句，识别结果会填进草稿，按回车才执行。运行中直接说“等等”还不能打断。

当悬浮条显示「等你确认」时，核对上方的目标和操作。点「确认本步」只放行当前一次，60 秒内未确认就结束本轮，重新规划后需要重新确认。也可以直接点「改要求」或「停止」。如果模型只提出问题，点「继续任务」补充说明。CLI 遇到需要确认的操作会结束本次运行，不能从窗口版恢复 CLI 的进度。

## 下载后怎么用（三步）

1. 打开 [Releases](https://github.com/youzimao123/Superdive/releases/tag/v0.8.4)，下载 `Superdive-v0.8.4-win64.zip`，解压到任意文件夹。`Superdive.exe` 和 `_internal` 要保持在同一层，不要只拷走 exe。
2. 双击 `Superdive.exe`。第一次可以选「离线演示」熟悉界面（不会操作电脑）；要真的操作，点「模型设置」填入你自己的视觉模型 API Key（支持 OpenAI 兼容接口、千问实时等）。
3. 输入任务，先用「预览」看模型建议的下一步；确认没问题再切「执行」。在线预览也会把任务和截图发给所选模型。第一次执行前会请求控制授权。随时连按两次 `Esc` 急停。

任务完成后不用重头再说：点结果里的「继续任务」直接接着说“再补充一段……”或“把语气改正式一点”，会沿用同一个任务目标、最近 12 轮摘要和当前最近 24 步；点「新任务」才会清空上下文和白板。

可选语音：打开左下角「语音输入」和「连续对话」，点一次麦克风后直接说，停顿约 0.8 秒会自动识别并执行；这一轮做完会继续听下一句，再说“再……”“换成……”就能接着做。详见下文「可选语音」「连续对话」。

> [!NOTE]
> 这是实验性项目：它真的会操作你的桌面。请全程看着，先在无关紧要的窗口试；不要用它处理付款、删除、发送消息、输入密码或验证码等高风险操作。安装包不包含任何 API Key，模型和语音识别需要联网。

> [!IMPORTANT]
> 需要 Windows 10/11 64 位。真实模型任务需要你自己的 API Key；没有 Key 可以先用「离线演示」体验界面与流程。macOS、Linux 暂不支持。

## 现在能做什么（功能与实现细节）

- **持续采样**：后台线程按 `--fps`（默认 2 帧/秒）截取主屏，只保留最新一帧，模型思考时画面也在持续更新。
- **规划**：把任务、最新截图（JPEG）、鼠标位置和最近动作历史发给任意 **OpenAI 兼容的视觉模型**（Chat Completions + `image_url`）。默认 `stream:true`：SSE 流式读取、动作 JSON 一完整就先返回、不等 `[DONE]`；端点不支持流式时本次自动回退非流式，后续记住该端点。HTTP 连接跨步骤复用（减少重复 TLS/连接建立）。可用 `SUPERDIVE_STREAM=0` 关闭流式做 A/B。默认单轮动作历史窗口 24 步（v0.7.0；连续任务的跨轮上下文另见下）；Chat 单次输出预算默认 `max_tokens=16384`（约可容纳 1 万字中文，可在 `.env` 用 `SUPERDIVE_MAX_TOKENS` 覆盖），prompt 仍要求短 thought / 摘要与短 wait。
- **千问实时模式（v0.3.2，实验性）**：模型设置里选「千问实时」，填百炼 API Key、地域和模型名；业务空间 ID 可选，填写后走业务空间专属 WebSocket，不填写会按 SDK 的提示回退共享网关。DashScope SDK 建立一条 WebSocket，文本任务作为 `input_text` 消息，屏幕帧每步压成 ≤1280 宽、≤256KB base64 的 JPEG 发送；模型调用 `computer_action` 返回一步动作，执行结果以 `function_call_output` 回传后在同一会话继续。输出只请求 `text`，手动模式关闭 VAD。真机验证的协议细节：① 每步发图前都要一条 100ms 静音 PCM（不是只在会话开头）；② 模型给的是 **0–1000 归一化坐标**，planner 再换回原帧像素；③ 单 WebSocket 会话第 9 轮会报 `Turn queue overflow: capacity=8`，所以每 8 轮主动换新会话，并携带最近 6 步执行摘要继续；④ 模型偶尔回裸 JSON 而非工具调用，能解析出合法 action 就接受并把结果下轮以文本回传，否则报错；⑤ 模型偶尔把点击写成 `"x": 305, 194}`（漏 `"y"` 键），v0.3.1 对这类 `x/from_x/to_x` 的紧凑坐标对做定向修复并补回 y 键；⑥ v0.3.2 在本地修复后仍无效（坏 JSON/缺 call_id/散文回复）时，在同一会话里自动让模型重发一次（用 `function_call_output` 回错误或发纠正消息），只重试一次；多动作或服务端错误不重试；⑦ v0.3.5 坐标超出 0–1000 时不直接终止，而是把原参数和“必须用 0–1000 归一化坐标、不能用图片像素”的提示一起回给模型，让它在同一会话重发一次；仍越界才报错，错误信息会带原始参数。没有麦克风。
- **DeepSeek / 火山方舟兼容**：`deepseek-flash`、豆包视觉模型都默认开启思考模式，会先输出 `reasoning_content`（同样算 `max_tokens`）；在早期 260 token 预算下很容易把输出吃光，导致“流式响应没有返回任何文本”或 JSON 只返回半截。v0.2.3/v0.2.6 对 `api.deepseek.com` 和 `ark.*.volces.com` 自动附加 `thinking: {"type":"disabled"}`；其他 OpenAI 兼容端点不会收到这个额外字段。v0.5.3 起单次输出预算默认 16384 token，通常足够容纳 1 万字中文和 JSON 包装；想恢复思考模式可在 `.env` 设 `SUPERDIVE_THINKING=default`（此时至少 2048 token）；第三方 DeepSeek 代理可设 `SUPERDIVE_THINKING=disabled`。
- **火山方舟 / 豆包怎么填**：Base URL 必须是 **`https://ark.cn-beijing.volces.com/api/v3`**（不是 `https://console.volcengine.com/v1`，那是网页控制台，会 302 重定向到登录页/HTML）。模型名填方舟控制台「在线推理 / 模型列表」里**已开通**的视觉对话模型 ID，例如 `doubao-seed-2-2-turbo-261215` 或 `doubao-seed-evolving`（以账号实际开通为准；仅出现在 `/models` 目录不代表已开通，未开通会报 `ModelNotOpen`）。**`Doubao-Seed-Realtime-1.0` 是实时音视频 WebSocket 模型，不是 Chat Completions 型号；Chat 模式不能填它，v0.3.0 的实时模式接的是千问 Realtime，不是豆包 Realtime**；v0.2.6 的设置表单和 planner 会直接给出这个提示。
- **动作后 UI 稳定窗**：真实执行一个动作后，下一张给模型的截图必须是在动作结束约 0.45 秒之后才拍的。DeepSeek 每步只需约 1 秒；若不等待，下一帧可能还是开始菜单正在展开/收起的画面，模型会以为菜单没开又按 Win，形成无限循环（v0.2.4 的核心修复）。`wait` 动作后只额外等 0.05 秒，`move` 不额外等。
- **画面变化检测 + 循环保护（v0.3.3）**：每次有新截图后先与上一帧比较（JPEG 摘要不同时用 64×40 灰度缩略图：平均差 ≥0.6 或 ≥0.2% 像素差 ≥16 视为变化，忽略时钟等小噪声），把 `[observation after previous action: screen changed/unchanged]` 追加进上一步结果供模型参考。若相同状态改变动作（click/double_click/type/key/launch/scroll/drag）连续 2 次执行后画面都不变，立即以 `loop` 状态停止（CLI 退出 1，GUI 显示错误），避免反复点无效位置。若最后一步是状态改变动作且画面没变，模型第一次 `done` 会被拒一次。若再次报告完成但仍没有观察到变化，v0.8.0 会显示「结果待核实」。`wait`/`move` 不触发循环保护。
- **实时请求可打断（v0.3.4）**：`run_task` 把 `stop_event` 绑给实时 planner；后台监听线程在停止时调用 `response.cancel`。若服务端还没发 `response.created`，先记下“取消请求”，等 `response.created` 到达后立刻发 cancel（避免服务报“Cannot cancel response before response.created”），随后 `response.canceled` / `response.done(status=cancelled)` 结束等待；循环识别到停止事件后返回“已急停”，不再报成模型失败。v0.8.0 起 Chat 和实时模式均可在本地停止等待，迟到的答复不能执行。发出去的请求仍可能由服务商继续处理或计费。真实测试：`response.created` 后按停止，0.11s 退出；较早按停止则等 `response.created` 到达再取消，约 1.8s。
- **可选语音（v0.4.0；v0.5.2 增加连续对话，默认关闭）**：主窗口「语音输入」打开后，主窗口和悬浮条出现麦克风按钮。普通模式点一下录一句（最长 20 秒，再点一次结束），音频用 `qwen3-asr-flash`（复用百炼 API Key/业务空间/地域）转文字填入任务框，先确认再开始；「结果播报」用 Windows 自带中文语音（SAPI）在任务完成/出错时读出结果。三个开关即时写入 `.env` 的 `SUPERDIVE_VOICE_INPUT` / `SUPERDIVE_VOICE_CONTINUOUS` / `SUPERDIVE_VOICE_OUTPUT`；实时规划会话本身仍不接收麦克风音频。
- **连续对话（v0.5.2）**：同时打开「语音输入」和「连续对话」后，点一次麦克风持续聆听；停顿约 0.8 秒自动断句、识别并作为下一句自动执行，每轮结束后约 1.4 秒自动继续听，后续指令会自动沿用连续任务上下文（最初目标、最近 12 轮摘要、最近 24 步）。任务运行时不收音（听完→执行→再听，半双工轮次），所以不会边说边做，也不会把执行中的模型回复或播报误当新指令；如果打开「结果播报」，会等播报结束并安静约 0.35 秒后再继续听。再点麦克风结束连续对话；点停止、连按两次 Esc 或结果页「新任务」也会结束本次对话。若开始时有已填写草稿，点麦克风会先执行草稿，完成后自动继续听。语音仍走本地断句 + 百炼整句 ASR，不把音频送进实时规划会话。
- **动作**：模型每次返回一个 JSON 动作，支持 `click`、`double_click`、`move`、`type`、`key`、`launch`、`scroll`、`drag`、`wait`、`draw`、`done`。`draw` 是 v0.6.0 的透明画板动作，专门用来讲解和标注屏幕内容。`launch` 按开始菜单 `.lnk` 名称直接启动已安装软件（比如 `{"action":"launch","app":"WPS Office"}`），不再让模型去猜任务栏小图标。
- **launch 会切前台**：启动前记录所有可见顶层窗口；`os.startfile` 后等待新出现的主窗口（若应用已在运行，则按应用名字匹配已有窗口标题），最多约 5 秒，然后用 `AttachThreadInput` + `SetForegroundWindow` + TOPMOST→NOTOPMOST 等方式激活并置前，返回 `focused window '…'`。v0.2.5 前只是启动，豆包窗口会停在 Edge 后面，模型看到并点击的其实是浏览器，于是“鼠标乱动”。
- **坐标换算**：模型在缩略截图坐标里写坐标，执行时按比例换算到真实主屏（已处理 DPI 缩放）。
- **安全默认**：CLI 不加 `--live` 时只做**一步预览**，不会动鼠标键盘；`--live` 会先要你输入 `yes` 确认。GUI 则是一次性授权后默认直接执行，`只预览，不操作` 保留为可选模式。
- **急停**：live 时连按两次 **Esc** 立即停；也有 `--max-steps`、`--max-seconds` 上限。
- **失败可解释 + 早停（v0.5.1）**：执行器失败现在带 `kind` / `hint` / 目标窗口（标题、类名、PID、进程名、是否管理员）/ `WinError`。窗口消息被拒时，如果目标进程是管理员权限，会明确提示“请以管理员身份启动 Superdive 后重试，或关闭该程序的提权进程”，不再只说“目标窗口拒绝虚拟鼠标消息”。同类失败重复 2 次（成功的 `wait` / `move` 不算进展），或自上次成功改变状态的动作后累计失败 4 次，就返回 `stalled` 提前停止；界面显示“连续失败，已停止”和建议。无效动作重复 2 次也会提前停止。
- **标题栏/边框点击与防误点（v0.5.4）**：`click` / `double_click` 落在被操作窗口的标题栏或可调整边框时不再报错：单击把该窗口激活到前面，双击标题栏最大化/还原；标题栏按钮（最小化/最大化/关闭）和滚动条仍保留原限制，会给出明确错误。相同位置的点击连续出现两次、但画面只有焦点框或光标闪烁之类的小变化时，也会按“可能点偏了”停止，不再一直空点。失败时会在运行目录保存 `failure-*.png`，用红圈标出尝试点击的位置；步骤日志里会写 `failure_screenshot` 文件名。
- **Windows 设置/现代应用真实鼠标兜底（v0.5.5）**：Windows 设置这类 UWP/XAML 窗口不响应虚拟窗口消息，所以点击和滚动遇到 `SystemSettings.exe` / `ApplicationFrameHost.exe` / `ApplicationFrameWindow` / `Windows.UI.Core.CoreWindow` / WinUI 窗口时，会自动改用系统真实鼠标事件（会移动鼠标指针）；记事本、WPS、资源管理器等默认使用不移动指针的虚拟鼠标。`launch("Windows Settings" / "设置")` 现在直接走 `ms-settings:`，不会再误匹配 File Converter Settings。点击结果里会带 `via real mouse` 或 `via virtual mouse` 以及目标进程/窗口类型，方便排查。
- **通用真实鼠标兜底（v0.5.6）**：没认出来的普通窗口，同一个位置连续两次虚拟点击都没有明显画面变化时，不再直接停下：用真实鼠标在同一位置重试一次，并多等约 0.8 秒再判断；如果仍没有变化就停止并提示可能点偏或控件无效，不会无限重试。重试成功后，本次任务里该窗口后续点击/滚动直接用真实鼠标；Windows 设置/UWP/WinUI 仍从第一次就用真实鼠标。重试会在运行记录里标成“重试”，步骤日志里带 `retry: true`。
- **透明讲解画板（v0.6.0）**：普通 DeepSeek/OpenAI 兼容 Chat 在读到“讲一下这个公式”“标一下这里”“这里什么意思”这类指令时，可以输出 `draw` 动作：在现有透明观察层上叠加 SVG 粉笔板书（圈、下划线、箭头、曲线、坐标草图、文字标签）和一个深色说明卡片（`note`、`title`、可选位置 `box`）。可以分多步 `draw` 逐层补充，`draw` 只带 `clear:true` 可擦除。画板只画在 Superdive 的叠加层上，不点击、不输入、不移动真实鼠标、不改文献本体；讲解结束后画板会留着让你看，继续追问会带上上一轮讲解记录（最近 4 轮）；点“新任务”或说“擦掉”清空。模型看到的截图不包含画板（`WDA_EXCLUDEFROMCAPTURE`），不会把标注误当成界面按钮。v0.6.0 先支持普通 Chat，v0.6.1 已接入千问实时；离线演示暂未接入 `draw`；白板没有手写动画、交互式擦除和完整 LaTeX 排版。
- **千问实时接入画板（v0.6.1）**：千问实时工具新增 `draw`，用 `marks` 数组（circle / ellipse / line / arrow / underline / box / text / pen）和 0–1000 归一化坐标；说明框 `box` 也按归一化换算。程序把标注转换成与 Chat 相同的 SVG 白板（保留贴纸文字底板/描边），支持 `clear`、`note`、`title`。真实千问实时模型对测试公式返回一次 `draw` + `done`：圈出 m、用箭头和彩色短标签说明 E / m / c²，右上说明框 60 字；渲染检查正常。离线演示仍未接入。
- **连续任务（v0.7.0）**：任务完成后点结果里的「继续任务」，直接接着说“再补充一段……”“把语气改正式一点”；不开启新任务。沿用同一个任务线程：最初目标常驻，最近 **12 轮**用户要求和结果摘要，更早的轮次压进「任务总档案」，Chat 还带当前最近 **24 步**的紧凑动作历史；截图始终只发当前一张。文本上下文总预算约 **16,000 token**（按中英文估算，超了先裁旧步骤/旧轮次，原目标和最新指令不丢）。每次继续的 `run.json` 会写 `thread_id`、`turn`、`continued`。点「新任务」或悬浮条菜单里的“新任务（清空连续上下文）”才清空线程和白板。千问实时沿用同一线程的文本摘要（跨会话不注入原始 24 步）；连续语音和透明讲解也改用同一线程。线程上下文只存在本次进程内，重启不保留。
- **日志与计时**：每一步的动作、结果、截图尺寸、`model_seconds` / `step_seconds` / 流式 timing 写进 `runs/<时间>-毫秒/steps.jsonl`；失败步骤还包含 `error_details`（`kind`、`hint`、`target`、`winerror`）；运行目录的 `run.json` 记录任务、模型、预览模式、开始时间和版本。主窗口运行记录每步末尾显示 `[5.2s]`。CLI 的 `--keep-frames` 可保存 JPEG。窗口版报错可能额外保存诊断截图。v0.8.0 窗口版还记录 `result.json`，含状态、整轮耗时及停止信号到本地清理完成的 `stop_ack_ms`。步骤里的 `first_action_ms` 和 `step_end_ms` 从执行循环开始计时，前者记录首次派发非等待动作的时间。
- **离线可测**：自带 `mock` 规划器和本地 mock HTTP 服务，不填 API Key 也能验证整条链路。
- **主窗口**。点击任务示例填入草稿，可继续编辑。按 `Ctrl+Enter` 提交。切到「运行记录」可查看当前步骤并打开日志文件夹。
- **悬浮条**。可以拖动，按回车提交，点击左侧切换执行或预览。执行时显示计时、「改要求」和「停止」。执行结束后主窗口保持收起，点展开可查看详细记录。
- **一次性控制授权**：第一次真实执行时弹出授权对话框（看屏、动手、外发、停止方式都写明）。允许后记住在本机 `consent.json`，之后不再逐次确认；菜单里可「重置控制授权」。授权文件和 `.env` 一样不进 git。
- **Agent 自有光标 + 观察框**：真实运行时全屏覆盖一个鼠标穿透、点击穿透的透明层：围住最近前台窗口的蓝色观察框，以及标记动作落点的 Agent 箭头光标。观察层用 `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)` 排除在发给模型的截图之外，模型看不到自己的覆盖层。鼠标操作通过窗口消息投递，不移动系统指针。
- **全局快捷键 + 系统托盘**：`Ctrl+Shift+Space` 优先，若被系统/输入法占用会自动退到 `Ctrl+Alt+Space`（实际按键显示在托盘菜单里）。托盘菜单包含打开主窗口、唤起小框、重置授权、退出。
- **只允许一个实例**：重复双击 `Superdive.exe` 不会叠出第二个 Agent/顶栏/托盘；第二个进程会通知已有实例把顶部小框唤到前台后退出。每次运行的日志目录带毫秒后缀，避免同一秒启动时互相覆盖；授权框还开着时也拦住再次提交，防止同一进程重复开会话。
- **模型设置弹窗**：点「模型设置」可以选离线 mock、OpenAI 兼容 Chat，或千问实时音视频；各组配置分别写入本机 `.env`，并记住所选规划器。

## 快速开始

开发环境使用 Python 3.11+ 和 PySide6-Essentials。依赖见 `pyproject.toml`。

### 直接运行 Superdive.exe

窗口版使用 PyInstaller 目录模式，**`Superdive.exe` 和 `_internal` 需要放在一起**。

- 双击 `Superdive.exe` 打开主窗口和悬浮条。默认执行，首次执行须授权。选择「预览」只显示下一步建议。在线模型在预览时也会收到任务与截图。
- 点击任务框左下角的模型名或右上角的设置图标，选择「兼容接口」「千问实时」或「离线演示」。
- 悬浮条的箭头按钮提交任务，展开图标打开主窗口。「仅预览 · 未执行」表示尚未操作电脑，点击「执行任务」会重新开始规划和执行。
- **快捷键与托盘**：按 `Ctrl+Shift+Space`（被占用时自动退到 `Ctrl+Alt+Space`，实际组合显示在菜单里）可从任何应用唤起顶部小框并聚焦输入框；托盘菜单同样能打开主窗口、唤起小框、重置授权和退出。
- **连续对话怎么用**：勾选主窗口左下角「语音输入」和「连续对话」，点麦克风后直接说话。顶部条会显示「正在聆听…」；说完一句会自动执行，完成后自动继续听下一句，可以直接说「再……」「换成……」。想结束就再点一下麦克风（图标会变成停止方块）。只想把语音转成文字、先确认再执行时，不要开「连续对话」。
- **更大的运行额度**：GUI 一次运行上限 **60 步 / 15 分钟**（之前是 12 步 / 2 分钟）；CLI 默认 **50 步 / 600 秒**。同时截图宽度从 1280 提到 **1920**，任务栏小图标看得更清楚。
- 一次性授权框（或第一次的窗口）关闭之后，Superdive 会等约 0.7 秒让界面彻底刷新消失，再截第一帧——避免模型把 Superdive 自己的弹窗当成操作障碍。
- 点击主窗口右上角的 × 收起窗口。彻底退出请用悬浮条「⋯」或托盘菜单。

重新打包窗口版：`.\build-gui-exe.cmd`（需要本机 PyInstaller，本机 `.venv` 已可用）。

> 命令行参数（`--task`、`--live`、`--capture-test` 等）属于下面的 CLI，不再由窗口版 `Superdive.exe` 解析；要用 CLI 请用 `run.cmd` 或 `.venv\Scripts\python.exe -m superdive`。

### 用 Python 直接运行（开发用）

```powershell
cd D:\path\to\Superdive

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

1. 最简单：打开 `Superdive.exe`，点右上「模型设置」，选「兼容接口」，填 Base URL / 模型名 / API Key 后保存。它会把值写入本项目的 `.env`。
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

> 端到端自动测试用的是本地 mock 模型；已在当前配置的真实模型（`gpt-6.1-terra`）上验证过单步预览，例如「打开WPS」会返回 `launch / WPS Office`。完整真实任务的稳定性仍需实战验证。模型必须支持 OpenAI 风格的图片输入。

### 千问实时模式（v0.3.0，实验性）

在你的百炼账号开通 `qwen3.8-omni-flash-realtime` 并拿到 API Key 后：

1. 打开 `Superdive.exe` →「模型设置」→ 选「千问实时」。
2. 填实时模型名（默认 `qwen3.8-omni-flash-realtime`）、地域（`cn-beijing` 或 `ap-southeast-1`）、API Key，保存。业务空间 ID 可选（在百炼控制台的业务空间详情里）；填写后走业务空间专属网关，不填则按 SDK 回退共享网关。**Key、地域、模型必须配套**。
3. 先切「预览」跑一次，看日志里有没有 `qwen-realtime:...` 的名字和动作摘要；再试真实任务。

也可以写进 `.env`（模板见 `.env.example`）：

```dotenv
SUPERDIVE_PLANNER=qwen_realtime
SUPERDIVE_REALTIME_MODEL=qwen3.8-omni-flash-realtime
SUPERDIVE_REALTIME_WORKSPACE=llm-你的业务空间ID   # 可选，不填走共享网关
SUPERDIVE_REALTIME_REGION=cn-beijing
SUPERDIVE_REALTIME_API_KEY=sk-你的百炼Key
```

命令行预览：`.\.venv\Scripts\python.exe -m superdive --planner qwen_realtime --task "打开豆包发你好"`。

当前限制：

- 模型实时会话只用**文字输入**、只请求 `text`；语音（含 v0.5.2 连续对话）始终走独立的本地断句 + ASR 通道，不把麦克风音频送进实时会话。每步发图前都发 100ms 静音 PCM，仅为了满足 WebSocket 服务要求的「每次发图前都有 `input_audio_buffer.append`」协议前置，不采集麦克风。
- 每步仍要等模型决定动作和 UI 稳定窗；这不是官方的“边说边写”，真正的连续推流/流式多动作还没做。实测一轮任务里首步 2.9–3.5s，后续步骤约 0.8–1.5s（模型调用），比 Chat 模式快，但没达到零等待。
- 真实百炼已跑通 `打开豆包发你好`：5 步、12.4s，动作是 launch 豆包 → 点输入框 → 输入“你好” → 点发送 → done；结束后另截屏确认豆包收到了“你好”并回复。模型在发送按钮后 0.45 秒的截图上还没看到跳转就报了 done，所以实时提示里补了“没看到发送结果先 wait 再确认”；本次实际消息已发出。长任务和更多应用还需要测试集验证。
- 单会话硬上限实测为 8 轮；planner 第 9 轮前主动换会话并带最近 6 步摘要（已验证连续 11 轮 wait 能完成）。换会话会丢失 6 步之前的细节；这是实测后的规避方案，不是官方保证。
- 若报 `InvalidParameter` / `tools is invalid` / 连接 401 等，先检查地域、Key 是否配套，模型是否已开通；业务空间 ID 可选但不填会走共享网关。
- 不支持 `Doubao-Seed-Realtime-1.0`；它走另一套豆包语音 WebSocket，当前未接。

## 常用参数

以下是 **CLI**（`run.cmd` / `.venv\Scripts\python.exe -m superdive`）的参数；窗口版直接在界面里操作。

| 参数 | 说明 |
|---|---|
| `--task "..."` | 任务文本 |
| `--planner openai\|qwen_realtime\|mock` | OpenAI 兼容 Chat 视觉端点、千问实时 WebSocket、或离线假规划器 |
| `--realtime-model` / `--realtime-workspace` / `--realtime-region` / `--realtime-api-key-env` | 千问实时模式的模型、业务空间、地域、Key 环境变量名（默认读对应 `SUPERDIVE_REALTIME_*`） |
| `--live` | 真正执行动作（默认为只预览一步） |
| `--yes` | live 模式跳过确认 |
| `--fps 2` | 后台采样帧率，0.1–10 |
| `--max-width 1280` | 发给模型的截图最大宽度 |
| `--max-steps 50` / `--max-seconds 600` | live 模式的步数和时间上限（GUI 为 60 步 / 900 秒） |
| `--keep-frames` | 把发给模型的截图保存到 `runs/` |
| `--capture-test` | 只截屏检查采集是否正常 |

## 安全边界（重要）

- CLI 默认只预览；GUI 是**一次性授权后默认直接执行**。授权后它就能点击窗口和敲键盘，可能误点到任何东西，请全程在场。
- 仅对模型标记和本地规则识别出的敏感动作逐次确认，例如 Delete、Ctrl+Enter 和部分发送、删除操作。规则无法识别所有按钮，也不检测密码框或敏感应用。仍请全程在场，不要让它操作网银、付款、密码或验证码。
- 观察框和 Agent 箭头是**视觉覆盖层**（鼠标可穿透）；鼠标操作使用 Windows 窗口消息，部分程序或系统标题栏可能不响应。点击可改变窗口焦点，键盘仍为系统输入。
- 静态拦截 `Win+R`、`Win+L`、`Ctrl+Alt+Delete`。模型提示词无法替代对动作和目标的人工核对。
- 不使用管理员权限；无法操作以管理员身份运行的窗口，也无法通过 UAC 安全桌面。
- 截图会发给 `--base-url` 配置的模型服务商。窗口版可能在出错时保存诊断图，动作日志也可能含输入内容。分享日志前请检查。覆盖层本身用 `WDA_EXCLUDEFROMCAPTURE` 排除在发给模型的截图之外（系统不支持时仍会作为普通画面出现）。
- 双击 Esc 通过 `GetAsyncKeyState` 轮询。本地停止不必等待模型返回。已交给系统的按键或点击无法撤回，窗口内的自绘控件可能共享同一个输入焦点。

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
│ 预览 / live 状态机  │ ◀─────────────── │ PostMessage / SendInput │
│ 急停/步数/超时      │    执行结果        └──────────────────────┘
└────────────────────┘
```

目录：

- `superdive/capture.py` — DPI 感知、截屏、后台采样线程
- `superdive/actions.py` — 动作规范化、坐标换算、SendInput 执行
- `superdive/planner.py` — prompt、JSON 提取、OpenAI 兼容客户端、mock 规划器
- `superdive/realtime.py` — 千问实时模式：DashScope WebSocket、文本输入、屏幕帧压缩、`computer_action` 工具定义/解析、工具结果回传
- `superdive/loop.py` — 预览 / live 主循环
- `superdive/safety.py` — 快捷键拦截、Esc 急停
- `superdive/cli.py` — 命令行
- `superdive/gui.py` — Qt 窗口协调、任务线程、托盘和语音状态
- `superdive/ui/` — 主窗口、悬浮条、设置与授权弹窗、运行记录、图标和插画
- `superdive/overlay.py` — 鼠标穿透的观察框 + Agent 光标透明覆盖层、`WDA_EXCLUDEFROMCAPTURE`
- `superdive/desktop.py` — Win32 单实例与全局快捷键
- `build-gui-exe.cmd` — 打包窗口版 `Superdive.exe`（onedir，项目根目录）
- `tools/mock_model_server.py` — 本地 mock 视觉模型（HTTP）
- `tools/input_selftest.py` — 真实鼠标/键盘输入自测
- `tools/gui_smoketest.py` — 使用临时配置和模拟采样，检查 Qt 窗口、预览、执行、急停、观察层及托盘。界面截图放在 `runs/ui-preview/`。
- `tools/latency_probe.py` — 真实模型延迟探针：截图宽度 × 流式/非流式，只做 DRY-RUN 预览并保存 JSON 结果
- `tests/` — 单元测试

## 已验证 / 未验证

**已验证（2026-12-23 / 2026-12-24，本机）：**

- 截屏：主屏 2560×1600 → 最高 1920 宽 JPEG，鼠标位置读取正确；GUI 采样宽度 1920。
- 离线 mock 预览：显示一步计划但不执行。
- 离线 mock live：`wait → done` 两步循环，日志与退出码正常。
- HTTP 路径：本地 mock 模型收到两次带 `image_url` 的请求，模型回复被解析并执行到 `done`。
- 真实输入自测：SendInput 点击自测窗口按钮成功；Unicode 输入 `hello Superdive 你好` 成功；`Ctrl+A` 全选后替换为 `hotkey works 快捷键正常` 成功。
- v0.5.0 的 67 项单元测试通过，含 6 项新增界面回归测试；v0.5.1 新增 4 项失败诊断/早停单测后共 72 项全部通过；v0.5.2 新增 5 项断句/连续对话单测后共 77 项全部通过；v0.5.3 新增 2 项输出预算/截断提示单测后共 79 项全部通过；v0.5.4 新增 4 项标题栏点击、重复空点早停与失败截图单测后共 83 项全部通过；v0.5.5 新增 4 项 Windows 设置真实鼠标/启动匹配单测后共 87 项全部通过，ruff 与 Qt GUI 冒烟也通过。 v0.5.6 新增 5 项通用虚拟点击失败后的真实鼠标重试/窗口记忆单测后共 92 项全部通过，ruff 与 Qt GUI 冒烟也通过。 v0.6.0 新增 11 项白板渲染/绘制校验/说明上下文单测后共 103 项全部通过，ruff 与 GUI 冒烟也通过。 v0.6.1 新增 4 项千问实时 marks/坐标转换单测后共 107 项全部通过，ruff 与 GUI 冒烟也通过。 v0.7.0 新增 7 项长上下文/连续任务单测后共 114 项全部通过，ruff 与 GUI 冒烟也通过。 v0.8.0 新增 18 项中断/接管/确认单测后共 132 项全部通过，ruff 与 Windows GUI 冒烟通过。 v0.8.1 新增 5 项误报/自动重新观察回归测试后共 137 项全部通过，ruff 与 Windows GUI 冒烟通过。 v0.8.2 新增 4 项循环重复/意图显示单测后共 141 项全部通过，ruff 与 Windows GUI 冒烟通过。 v0.8.4 新增 1 项 launch/scroll 旧焦点回归测试后共 142 项全部通过，ruff 与 Windows GUI 冒烟通过。
- 静态检查（v0.4.1 起）：`.venv\Scripts\python.exe -m ruff check superdive tests tools` 全部通过；`pyproject.toml` 定义 E4/E7/E9/F 基础规则，`.[dev]` 可选安装 ruff。
- 真实模型单步预览：当前配置的 `gpt-6.1-terra` 对「打开WPS」返回 `{"action":"launch","app":"WPS Office"}`；本机开始菜单解析出 `WPS Office.lnk`。
- M2 真实延迟探针（2026-12-24，`tools/latency_probe.py`，任务「打开浏览器并搜索 deep seek」，DRY-RUN，每次仅 1 次采样）：1920 宽流式 5.36s vs 非流式 5.72s；1280 宽流式 6.53s vs 非流式 5.17s；流式 `ttfb_seconds` 约 5.16s，首 token 几乎等于整段完成。另测 `gpt-5.6-terra` 流式 5.03s、`gpt-6.1-sol` 5.51s。结论：**该端点主要是约 5 秒的首 token 等待，降分辨率或换同端点模型都没显著变快**；保留 1920 宽以维持图标识别准确度，流式仅作兼容与小幅收益。
- 最新单实例真实运行 `gui-20261224-121046-411`：7 步，步间 6–8 秒，总约 42 秒；步耗时已写入 JSON 与主窗口 `[Xs]` 显示。
- DeepSeek `deepseek-flash`（官方端点）延迟探针（v0.2.3，关闭思考）：1920 宽流式 1.67s（TTFB 0.95s，首 token 1.48s），同步 1.02s；agent 实际运行 `gui-20261224-124416-315` 7 步总约 13 秒。修复前流式出现空内容 / 半截 JSON，是思考 token 耗尽 `max_tokens`，不是网络或界面问题。
- v0.2.4 真实探针：按 Win 后等稳定帧再让 DeepSeek 决策，返回「点击开始菜单搜索框」；点击后再次等稳定帧，DeepSeek 仍决定再按 Win —— 证明纯靠等帧不够，根因还包括它选了不可靠的“搜索框点击路径”。加固 prompt 后同一模型/同一屏：`打开豆包 → {"action":"launch","app":"豆包"}`、`打开WPS → {"action":"launch","app":"WPS Office"}`，不再走开始菜单。动作后稳定窗等机制保留。
- v0.2.5 真实探针：豆包窗口被 Edge 遮挡时，`launch 豆包` 返回到焦点窗口「豆包」；把这张豆包在前台的截图交给 DeepSeek（历史含 launch），下一步返回 `{"action":"click","x":1000,"y":930}`（消息输入框），不再乱点被遮挡的 Edge 内容。
- v0.2.6 配置探针：`https://console.volcengine.com/v1` 会 302（网页控制台，不是 API）；当前火山 Key 在 `https://ark.cn-beijing.volces.com/api/v3/models` 返回 200、55 个目录模型，但试 `doubao-seed-evolving` / `doubao-seed-2-2-turbo-261215` 均报 `ModelNotOpen`（需要先在方舟控制台开通）；`Doubao-Seed-Realtime-1.0` 是 `wss://openspeech.bytedance.com/api/v3/realtime` 的 Seed-Realtime 实时音视频模型，不是 Chat Completions。
- v0.3.0 真实百炼实测（2026-12-24）：用户提供的 `sk-ws-` Key 在 `GET https://dashscope.aliyuncs.com/compatible-mode/v1/models` 返回 200，目录含 `qwen3.8-omni-flash-realtime`；未填业务空间 ID 时 SDK 回退共享网关 `wss://dashscope.aliyuncs.com/api-ws/v1/realtime`，连接后拿到 `session.created` 并完成 `session.updated`。真实两步探针第一步 `launch 豆包`，第二步 TTFB 0.156s、总 1.11s；发现模型返回的是 0–1000 归一化坐标（原样当像素会点到侧栏/任务栏），已改为按原帧比例换算。
- v0.3.0 真实端到端（CLI live，`runs/20261224-163216`）：任务「打开豆包发你好」5 步、12.4s：launch 豆包 → click (1063.68,938.4) → type 你好 → click (1380.48,979.2) → done；另截屏 `runs/state-after-live-success.jpg` 确认豆包中出现用户消息“你好”和回复“你好！有什么可以帮你的？”。成功前一次试跑（`runs/20261224-163025`）因错误地把归一化坐标当像素，点中任务栏误开 QQ，且连续 4 次重复点同一关闭位置，最终第 9 轮触发 `Turn queue overflow: capacity=8`；这是本轮发现并修复的问题。
- v0.3.0 协议探针：真实服务要求**每次** `input_image_buffer.append` 前都有 `input_audio_buffer.append`，否则第二轮回 `Error append image before append audio`。已改为每步发 100ms 静音 PCM；未采集麦克风。真实 wait-only 会话第 9 轮必现 `Turn queue overflow: capacity=8`；加入 8 轮轮换 + 历史摘要后，真实 11 轮 wait→done 任务完成（轮换时 `_turns_in_session` 从 8 重置为 1）。
- v0.3.3 真实复测（`runs/20261224-172152`，CLI live，任务「打开豆包发你好」）：7 步、20.0s；launch 豆包 → 点输入框 → 输入“你好” → press enter → wait 0.5s → wait 0.8s → 确认回复后 done；最终截图 `runs/20261224-172152/step-07.jpg` 看到新一条用户“你好”和豆包回复。循环保护/结果验证没有误伤正常任务；此轮模型主动等待并确认，未实际触发 done 守卫的拒绝分支（拒绝与重试路径由单测覆盖）。
- 专属网关验证（2026-12-24）：填入 `SUPERDIVE_REALTIME_WORKSPACE=ws-你的业务空间ID` 后实际 WebSocket 地址是 `wss://ws-你的业务空间ID.cn-beijing.maas.aliyuncs.com/api-ws/v1/realtime?model=qwen3.8-omni-flash-realtime`；关闭自动轮换（`max_turns_per_session=20`）后，第 1–8 轮 `wait` 正常，第 9 轮同样报 `Turn queue overflow: capacity=8`。**专属网关不能消除 8 轮上限，自动轮换保留**；Workspace ID 配置有效，会使用专属网关，但长任务仍以最近 6 步摘要续接。
- v0.3.4 真实取消：用真实千问实时会话在模型响应生成中按停止，`stop_event` 触发 `response.cancel` 后 **0.11s** 退出，planner 报“已取消当前模型响应”，`run_task` 在停止事件下记为 `stopped`；较早按停止（尚未收到 `response.created`）时不再触发服务端 `Cannot cancel response before response.created`，会在 `response.created` 到达后取消并约 1.8s 退出。
- v0.8.4 修复 launch/scroll 的旧焦点检查：`WindowsExecutor.execute` 中 launch 与 scroll 分支仍调用 `check_input(frame.focus)`，导致截图后焦点变化（切换模型、输入框交还焦点）时第一步就打不开应用或无法滚动；现改为只检查停止信号，点击亦通过目标窗口的 `_WindowPointer` 核对，输入/按键保留焦点逐步检查。新增 launch/scroll 回归测试，共 142 项通过。
- v0.8.3 修复同应用焦点误判：前台窗口 PID 相同但顶层窗口或焦点子控件变化时，不再当成“切换应用”直接暂停；输入/按键会重新观察后再继续，鼠标动作则结合目标区域变化判断。前台进程真的改变才暂停。覆盖 WPS 全选后 `Delete` 被反复拦下的场景。
- v0.8.2 防重复与意图显示：循环守卫新增 2–4 步“来回重复 3 次”检测（点击/双击/滚动/拖动；滚动按方向归一化），触发后以 `loop` 停止并说明重复类型；输入、按键、打开窗口等有进展的动作会清空循环窗口。运行条先显示“想：… · 动作”，提示词要求 thought 跟随用户语言并禁止 ping-pong。新增 4 项单测，共 141 项通过。
- v0.8.1 修复目标检查误报：相同前台窗口内的页面加载、焦点高亮和地址栏联想不再直接暂停，改为丢弃陈旧动作、自动重新观察并重新规划（最多连续 2 次，之后才暂停）；输入/按键仍核对输入焦点。鼠标动作不再被 Superdive 自身输入框的焦点交还或旧焦点子控件误拦；只有前台窗口真的切换才立即暂停。目标框改用强差异阈值，忽略悬停/光标闪烁。新增 5 项单测，共 137 项通过。
- v0.8.0 接管与改口：执行中可点「改要求」或按全局唤起快捷键暂停，暂停后输入新要求、留空则按原要求继续；快捷键暂停会清空输入框避免旧任务文字误入。停止/暂停把本轮（含第一轮和部分输入）写回任务线程，停止后须主动点「接着做」，不自动恢复。长输入每字符检查停止与焦点，拖动/组合键中途停止会释放按键；执行前重新核对窗口、焦点和目标区域，旧模型回复不能驱动动作。状态区分「已完成」「等你确认」「遇到阻碍」「结果待核实」；模型标记或本地规则命中的敏感动作需逐次确认，CLI 遇到确认即停止。新增 18 项单测，共 132 项通过；ruff、Windows GUI 冒烟通过；尚未做在线模型测速与真人语音测试。
- v0.7.0 连续任务与长上下文：新增 `superdive/thread.py`（`TaskThread`：原目标、最近 12 轮、最近 24 步紧凑动作历史、任务档案、约 16k token 文本预算）；`run_task` 新增 `initial_history`，Chat `history_limit` 从 4 提到 24；TopBar 新增「继续任务」按钮和“新任务（清空连续上下文）”菜单项；GUI 用统一线程替换白板专用的最近 4 轮 `_explanation_turns`，`_finish` 追加本轮摘要与最近 24 步，`run.json` 写 `thread_id/turn/continued`；Chat 续接注入线程上下文与最近步骤，千问实时只注入线程摘要；连续语音与透明讲解都走同一线程。新增 7 项单测，共 114 项通过，ruff 与 GUI 冒烟通过。
- v0.6.1 千问实时画板：`QwenRealtimePlanner` 的 action enum 加入 `draw`，新增 `marks/note/title/box/clear` 工具字段；实时指令覆盖坐标为归一化 0–1000，使用 `marks` 而非 `svg`；`_normalized_coords_to_frame` 将 marks 转成通用 SVG（circle/ellipse/line/arrow/underline/box/text/pen），同时换算 `box`，非法坐标触发重试。真实 `qwen3.8-omni-flash-realtime` 对 1280×800 合成公式页返回 draw（note 60 字、SVG 1939 字符）+ done；渲染后圆圈、箭头、彩色标签与右上说明框清晰，无正文覆盖。新增 4 项单测，共 107 项通过，ruff 与 GUI 冒烟通过。
- v0.6.0 透明讲解画板：新增 `draw` 动作和 `board.py` SVG 白名单/清理；`ObservationOverlay` 用 QtSvg 渲染矢量粉笔层，叠加可换行的深色说明卡片，任务结束保留白板、`clear:true` 擦除；GUI 把最近 4 轮讲解接到后续指令；提示词支持圈公式、拉箭头、写短推导、画草图，并在历史里省略大段 SVG；普通 Chat 路径支持，离线演示与千问实时暂未支持。真实 DeepSeek 视觉模型对自带的合成公式页面返回了一次 `draw` + `done`，实际渲染检查了圆圈、空白处标签、说明卡片与中文。新增 11 项单测（共 103 项）、ruff、GUI 冒烟通过，并用示例板书实际渲染预览检查文字/卡片/圆圈。
- v0.5.6 通用真实鼠标兜底：同一位置连续两次虚拟点击都没明显变化时，真实鼠标只重试一次并额外等约 0.8 秒；成功则本次任务记住这个窗口，后续点击/滚动直接用真实鼠标；仍无变化则停止并提示虚拟和真实鼠标都已试过。运行记录用“重试”行、日志用 `retry: true` 标记。新增 5 项单测，共 92 项通过，ruff 与 GUI 冒烟通过。
- v0.5.5 Windows 设置点击：识别 `SystemSettings.exe`、`ApplicationFrameHost.exe`、`ApplicationFrameWindow`、`Windows.UI.Core.CoreWindow` 和 WinUI 窗口，对这些现代窗口的点击/滚动自动改用真实鼠标事件，普通软件仍用虚拟鼠标。`launch("Windows Settings"/"设置")` 直接走 `ms-settings:`，不再误匹配 File Converter Settings。真实 Windows 11 设置窗口验证：`_click(548, 435)` 返回 `via real mouse [SystemSettings.exe/ApplicationFrameWindow]`，UI 树从主页切到“系统组件/有效释放存储空间”等系统页内容。87 项单测、ruff、GUI 冒烟通过。
- v0.5.4 标题栏/空点早停/失败截图：`_WindowPointer` 通过 `WM_NCHITTEST` 识别标题栏空白处和可调整边框（不含标题栏按钮与滚动条）；单击激活，双击标题栏最大化/还原。临时 Tk 窗口实测标题栏命中 `caption`、单击激活正常、双击进入最大化；真实截图里的旧错误不再出现。另加重复点击容错守卫（焦点闪烁不再清零次数）和带红圈的 `failure-*.png`，83 项单测、ruff、GUI 冒烟通过。
- v0.5.3 长文输出预算：Chat 单次 `max_tokens` 默认从 260 提到 16384，并支持 `.env` 的 `SUPERDIVE_MAX_TOKENS` 覆盖；本机 `deepseek-flash` 接受该上限，实测能返回 538 字/387 token 且 `finish_reason=stop`（旧上限 260 会截断）。当 `finish_reason=length/max_tokens` 且动作 JSON 没写完时，直接提示“回复太长被截断，可拆段或调大 SUPERDIVE_MAX_TOKENS”，不再只报 `no JSON object found`。79 项单测、ruff 和 GUI 冒烟通过。
- v0.5.2 连续对话：新增「连续对话」开关和 `ContinuousListener`/`UtteranceSegmenter`（16 kHz 单声道，360 ms 预录、约 0.8 秒静音断句、单句最长 28 秒），用 `qwen3-asr-flash` 识别后自动开始任务；每轮结束会带上前 4 轮的用户话和结果摘要继续下一轮。任务执行时不监听；停止/急停/「新任务」会结束对话，结束识别途中会丢弃迟到的识别结果。用合成 PCM + 假麦克风/假 ASR 走通多轮 GUI 流程，77 项单测、ruff 和 Qt GUI 冒烟通过；未做真人连续说话与真实 ASR 的端到端验收。
- v0.4.3 主窗口去小字：移除品牌行（`● SUPERDIVE / DESKTOP AGENT`）、标题副说明、模型详情副行、模式说明、语音提示、页脚和启动日志提示；三个开关合并成一行，主窗口只留标题、模型名 + 设置按钮、输入框、开关、开始按钮和运行记录（含「收起主窗口」「打开日志文件夹」两个功能链接）。61 个单测、ruff、GUI 冒烟和 Tk 截图检查通过。
- v0.4.2 界面放大：删除左侧星空主视觉 `_make_hero` 及对应 PIL 依赖，主窗口改为居中单栏（约 1000×910，按屏幕自适应，并避开顶部小框）；主标题 30、任务输入 20、日志 15、启动按钮 22，次要从 10–13 提升到 13–16；顶部条从 860×58 放大到 1000×72，输入 17、主要按钮 14–15，设置弹窗 680×720 并同步放大字段和按钮；页脚/占位符颜色加深。本机真实 Tk 截图检查主窗口、顶部条、设置弹窗均无截断；61 个单测、ruff、GUI 冒烟通过。
- v0.4.1 代码整理：删掉无引用的模块常量（`MOD_WIN`、`ACCENT`、`ACCENT_LIGHT`）和 8 个只写不读的实例状态（如 `ScreenSampler.captured`、`SingleInstance.error`、Chat planner 的 `last_text`）；统一 CLI 版本号来源并合并重复导入；GUI 的千问实时模型/Key/业务空间/地域读取合并为 `RealtimeConfig.from_env()` 快照，语音输入和状态栏复用同一份配置；补充 5 个配置/dotenv 单测与 ruff 检查配置。61 个单测、ruff、GUI 冒烟通过。
- v0.4.0 可选语音：真实默认麦克风 `MicrophoneRecorder` 录得约 0.7 秒、16 kHz 单声道 WAV；把 Windows 中文 TTS 生成的“打开WPS，新建一个Word，夸几句DeepSeek。” WAV 发给 `qwen3-asr-flash`，返回同文文本；用假录音/假 ASR 走通 GUI：开关关闭时按钮隐藏、勾选后主窗口与顶栏出现入口、录音→识别中→文字写回两处任务框，`.env` 即时保存两个开关。尚未做真人对着麦克风说一句的端到端听写，也未做语音播报的主观听感验收。
- v0.3.5 真实日志与修复（`runs/gui-20261224-182737-059`，WPS 文档排版任务）：第 33 步模型返回原始 `x=1082.0` 超出 0–1000 范围，被安全校验拦下，错误显示“实时模型坐标 x=1082.0 超出 0–1000 归一化范围”。现在这类越界坐标进入“一次纠正重试”：把原始参数与归一化坐标要求一起发回模型；仍越界才报错并在错误中带原始参数。unit test 覆盖重试成功与重试耗尽。
- M1 GUI 冒烟（2026-12-24）：`tools/gui_smoketest.py` 通过——圆角顶部小框 idle/running/result 截图、观察框 + Agent 光标截图证据、覆盖层鼠标穿透（`WindowFromPoint` 命中下方窗口）、`WDA_EXCLUDEFROMCAPTURE` 成功排除覆盖层、一次性授权对话框自动接受、离线 mock 预览 → 点「执行任务」live（wait → done）、默认执行模式 live 后保持、顶部小框直接提交预览、模型设置弹窗、托盘创建成功、隐藏小框后 `WM_HOTKEY` 消息循环把它唤回。
- 全局快捷键本机实际注册为 `Ctrl+Alt+Space`（`Ctrl+Shift+Space` 已被占用，走了回退档位）；托盘图标可用。
- 单实例：重复启动第二次时不能拿到互斥量，会给已有实例发 `Local\SuperdiveSummon` 事件并退出；对应单元测试通过。
- 顶部输入框占位回归：直接写入「打开」后 `_task_text()` 正确返回「打开」、占位标签隐藏、Entry 前景色始终为白色；清空后占位标签恢复显示。该检查已包含在 `tools/gui_smoketest.py` 中。

**未验证 / 还没做：**

- 真实模型的完整多步桌面任务成功率与成本（已跑过一次 7 步搜索任务和一次 5 步实时任务，但还没有固定任务集评测）。
- 真人对着麦克风连续对话的准确率/噪声鲁棒性、停顿阈值是否适合你的环境、语音播报的主观听感验收，以及边说边做/全双工打断。v0.5.2 只做了半双工轮次和整句 ASR（没有临时字幕）。
- 把每步约 5 秒的模型首 token 等待压下去：Chat 路径的同一端点/模型无显著改进；v0.3.0 实时路径首步约 2.9–3.5s、后续约 0.8–1.5s，已显著更快，但后续的连续推帧/流式多动作/边说边做语音还没做。
- 实时模式的长任务稳定性：单会话 8 轮硬上限用“轮换 + 最近 6 步摘要”规避，已验证 11 轮 wait 任务；尚未验证轮换后的复杂任务、多个应用、长文本输入，以及 `Turn queue overflow` 在摘要轮换前偶发时的自动重试。
- 画面变化检测只看整屏缩略图差异，不做 OCR/语义验收；若任务本来就不改变屏幕（如复制到剪贴板）而模型重复同一动作，可能被循环保护提前停止；此时重新发起任务即可。提前 `done` 的守卫是“最后一步画面没变时拒绝第一次 done”，并不能证明消息真的送达，只迫使模型再看一帧。
- 透明讲解画板的离线演示示例、手写笔画动画、交互式擦除和完整 LaTeX 排版还没做；白板标注依赖模型自己判断坐标，可能画偏或遮住内容。
- 连续任务的线程只在本次运行的内存中，重启应用后不保留；超过约 16k 文本预算后按固定规则裁掉旧步骤/压缩旧轮次，没有额外的模型自动总结。
- v0.8.0 的接管、改口和确认通过离线模拟与 Windows 窗口测试；尚未用在线模型和真人语音复测。运行中直接说“等等”还不能打断；敏感操作确认只覆盖模型标记和本地规则能识别的范围，仍可能漏掉风险。
- 不接受虚拟鼠标消息的应用兼容性。
- 多显示器、负坐标、不同 DPI 组合、管理员窗口。
- 连续视频流和其余 Skydive 对齐项见 [docs/ROADMAP.md](docs/ROADMAP.md)。

## 开发

```powershell
cd D:\path\to\Superdive
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe tools\input_selftest.py
.\.venv\Scripts\python.exe tools\gui_smoketest.py
.\.venv\Scripts\python.exe tools\latency_probe.py
```

## License

[MIT](LICENSE) © 2026 Superdive contributors.

如果这个项目对你有帮助，欢迎点一个 Star，或者提交问题和改进建议。
