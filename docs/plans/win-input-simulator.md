# Windows 鼠标键盘模拟与编排工具项目计划

## 目标

构建一个面向 Windows 10/11 的 Python 桌面端与命令行双栖鼠标移动点击、键盘按键模拟、脚本录制及流程编排工具（拟定项目名 `win-input-simulator`，CLI 命令 `win-sim`），满足以下核心目标：

1. **双模式输入模拟**：同时支持「系统级真实输入模拟（Win32 `SendInput`）」与「窗口消息级后台模拟（Win32 `PostMessageW` / `SendMessageW`）」，并抽象统一后端接口及跨平台 `DryRunBackend` 以便研发测试。
2. **完整的动作、延时与时序 API**：提供结构化的 Python API 与声明式编排 Schema，覆盖多种鼠标移动轨迹（瞬移、线性、贝塞尔/类人抖动、相对位移）、单/双/多击、长按、拖拽、滚轮、键盘按键/扫描码/组合键/文本输入、丰富的可中断延时与条件等待 API（固定/随机/正态分布/时间点对齐/漂移补偿节拍/条件等待/动作前后置延时）、间隔连点，以及定时/周期触发点击。
3. **脚本录制与转换**：支持通过 Windows 低级钩子录制真实鼠键操作，自动完成事件去噪、动作归并（单击/双击/拖拽/滚轮/组合键/延时）与坐标转换，支持直接转为可视化编排步骤（可继续二次编辑、套用循环/定时或切换后台模式），并支持导出为可独立执行的 Python 脚本（`.py`）或 JSON/YAML 编排文件。
4. **AI 友好的完整 CLI 与命令说明**：提供一等公民命令行接口（`win-sim` / `python -m win_input_sim`），覆盖单步原子动作、窗口枚举探测、编排校验与执行（支持文件与 `stdin` 管道）、定时触发、脚本录制与 `.py` 导出；内置 `--json` 结构化输出、`--dry-run` 预演、`--timeout-s` 防挂死、自描述 `schema` / `guide` 命令与完整命令参考文档，方便 AI 代理直接查询规范、生成编排并自动执行。
5. **可视化编排、设置与安全执行**：提供桌面 GUI，支持在**设置界面**中浏览/搜索/勾选并绑定目标窗口（含子窗口、高亮闪烁验证与重启后自动重绑）、坐标拾取、脚本录制浮动控制条、动作步骤编排（顺序、循环、延时、参数配置）、定时任务管理、执行日志监控，以及全局急停热键与防卡键保护。

## 范围

- **包含**：
  - 独立 Python 项目脚手架（`pyproject.toml`、CLI 入口 `win-sim`、分层模块结构、日志、配置、测试与 Windows 打包脚本）。
  - 输入后端抽象层与三种实现：
    - `SendInputBackend`：系统级鼠标/键盘输入，支持多屏虚拟桌面坐标、Per-Monitor DPI V2 适配、硬件扫描码与 Unicode 文本输入。
    - `WindowMessageBackend`：基于 `HWND` 的后台窗口消息投递（`WM_MOUSEMOVE`、`WM_L/R/M BUTTON*`、`WM_MOUSEWHEEL`、`WM_KEYDOWN/UP/CHAR`），支持客户区坐标转换与子窗口定位。
    - `DryRunBackend`：无副作用模拟后端，用于非 Windows 环境开发、自动化测试、CLI 预演与 GUI 演练模式。
  - **延时与等待 API 模块（`core/timing.py`）**：
    - 可中断高精度时钟与等待器（响应急停取消与暂停/恢复，Windows 可选高分辨率计时器 `timeBeginPeriod(1)` + 尾段校准）。
    - 固定延时（`wait_ms` / `wait_s`）、随机延时（`wait_random`，支持均匀分布与截断正态分布）、对齐目标时间点等待（`wait_until`）、漂移补偿节拍等待（`Pacer` / `wait_next_tick`，扣除动作耗时保持稳定频率）。
    - 条件等待：等待窗口出现/可见/激活（`wait_for_window`）、等待人工按键继续（`wait_for_key`）、自定义断言轮询（`wait_for_predicate`）。
    - 全局延时策略（`DelayPolicy`：倍速缩放 `speed_scale`、全局步骤默认间隔与抖动）以及所有动作步骤的 `delay_before_ms` / `delay_after_ms` 前后置延时配置。
  - 移动轨迹与操作 API 层：瞬移/线性/贝塞尔曲线移动、随机偏移抖动、点击/连点/长按/拖拽/滚轮、键盘/组合键/文本、间隔点击（按次数或时长，支持随机间隔抖动与漂移补偿）、定时点击（倒计时、绝对时间点、周期/Cron 触发）。
  - **脚本录制与脚本生成模块**：
    - 录制源抽象 `RecorderBackend`、`Win32HookRecorder`（独立消息泵线程 `WH_MOUSE_LL` / `WH_KEYBOARD_LL`）与跨平台 `MockRecorderBackend`。
    - 录制过滤与防误录：忽略自身软件窗口操作、过滤控制热键本身、可选过滤程序注入事件（`INJECTED` 标志）、支持全局屏幕坐标或绑定目标 `HWND` 客户区相对坐标录制。
    - 原始事件归并编译器（`EventCompiler`）：鼠标移动采样/抽稀策略（不录轨迹 / 仅起终点与拖拽 / 按时间与位移抽稀）、自动识别单击/双击/长按/拖拽/滚轮/组合键/文本、延时压缩与倍速回放配置。
    - 多格式输出：一键生成可编辑 `Workflow` 编排步骤，以及导出可读的独立 Python 脚本（`.py`）与 JSON/YAML 编排文件。
  - 编排与调度引擎：顺序步骤、固定次数/时长/无限循环、各类延时与条件等待步骤、倍速回放、暂停/恢复/中断、多线程非阻塞调度、输入资源互斥锁、异常及中止时自动释放已按下按键（防卡键）。
  - **命令行接口（CLI）与 AI 使用文档**：
    - 基于 Typer 的分层命令 `win-sim`（`windows` / `mouse` / `key` / `wait` / `run` / `validate` / `schedule` / `record` / `export-py` / `schema` / `guide` / `gui`）。
    - 统一规范：`--json` 标准输出（日志走 `stderr`、结果走 `stdout`）、`--dry-run` 演练、`--timeout-s` 超时保护、`stdin` 管道输入（`win-sim run -`）、规范退出码定义。
    - 完整命令参考手册 `docs/cli-reference.md` 与面向 AI 代理的脚本编排速查文档 `docs/ai-scripting-guide.md`（含常见编排模板、窗口定位流程、先 `validate`/`--dry-run` 再真实执行的标准套路）。
  - 桌面 GUI（拟采用 PySide6 / Qt 6）：
    - **设置界面与目标窗口选择**：内置设置面板/页面，支持刷新与关键字搜索当前 Windows 运行中的窗口列表（展示标题、进程名、PID、类名、`HWND`、客户区尺寸与 UIPI 权限状态），直接点击选中绑定为默认目标窗口；支持选择子窗口（`child_path`）、与准星拾取器联动、点击「高亮闪烁边框」确认选对窗口、发送连通性测试消息、以及按「进程名 + 类名 + 标题规则」持久化保存并在窗口重启后自动重绑；选中的目标窗口自动作为流程执行与脚本录制的默认目标（单步可继承或覆盖）。
    - 编排与工作台：流程列表管理、步骤编排与属性编辑器（含独立延时节点与步骤前后置延时编辑）、脚本录制配置与置顶迷你录制条、录制结果预览编辑、窗口/坐标实时拾取工具、定时任务面板、运行控制与结构化日志视图、方案/脚本导入导出。
  - **全局安全机制与管理员提权引导**：
    - **启动管理员权限检测与提示（`backends/win32/uac.py`）**：Windows 启动时自动检测当前进程是否具备管理员权限（`IsUserAnAdmin` / `TokenElevation`）；若为普通权限，GUI 启动即弹出明确提示，说明向提权窗口发送消息、全局钩子录制与全局急停热键需要管理员权限，提供「以管理员身份重新启动（调用 `ShellExecuteW(..., "runas", ...)` 触发 UAC 并原样透传参数）」「以普通权限继续运行（状态栏持续展示权限徽标，并可在设置界面随时一键提权）」及可选「下次不再提示」开关；CLI 非管理员运行真实输入/录制子命令时在 `stderr` 与 `--json` 元数据中提示权限状态，不以弹窗阻塞 AI 自动化脚本。
    - 全局急停热键（Win32 `RegisterHotKey`）、录制启停全局热键、可选鼠标急停角、目标窗口 UIPI 权限冲突检测与文档说明。
  - 自动化测试（核心算法、高精度可中断延时/节拍器、API、事件归并编译器、Python 脚本生成器、编排器、调度器、CLI 全子命令与退出码测试、Win32 参数构造 Mock 测试）与 Windows 打包交付脚本（PyInstaller，支持 GUI 与 CLI 入口）。
- **不包含**：
  - **任何侵入式/浸入式点击与进程注入手段**：不做 DLL 注入、目标进程内存读写、远程线程/内联 Hook、内核级驱动注入（如 Interception / KMDF 驱动）或绕过反作弊/系统保护机制的能力，严格仅使用 Windows 标准公开用户态 API。
  - 图像识别（OCR / OpenCV 模板匹配找图点击）与复杂条件脚本 DSL（可在二期作为插件节点扩展）。
  - 远程联机控制或外部 HTTP API 服务（默认本地桌面应用 + CLI + Python SDK，如需要远程 API 触发待确认是否列入一期）。

## 拟定技术方案与架构

### 1. 目录规划（待确认仓库位置后初始化）

```text
win-input-simulator/
├── pyproject.toml                  # 注册 console_scripts: win-sim = win_input_sim.cli.main:app
├── docs/
│   ├── architecture.md
│   ├── cli-reference.md            # 完整命令行参数、示例与退出码说明
│   ├── ai-scripting-guide.md       # 面向 AI 代理的脚本生成、校验、Dry-Run 与执行指南
│   └── windows-limitations.md      # UIPI/管理员权限、高DPI、后台消息及低级钩子超时限制说明
├── src/
│   └── win_input_sim/
│       ├── __main__.py             # 支持 python -m win_input_sim
│       ├── core/
│       │   ├── models.py           # 坐标、按钮、按键、延时、动作、录制选项与流程 Schema (Pydantic v2)
│       │   ├── config.py           # 应用全局设置持久化（默认目标窗口规则、默认后端模式、热键、日志级别）
│       │   ├── timing.py           # 高精度可中断延时、随机/正态延时、wait_until、漂移补偿节拍器与条件等待
│       │   ├── motion.py           # 轨迹生成器：瞬移/线性/贝塞尔/缓动/抖动
│       │   ├── api.py              # 面向编程调用的高层 Mouse/Keyboard/Delay/InputClient API
│       │   └── safety.py           # 按键状态追踪（防卡键）、急停/暂停令牌、急停角检测
│       ├── backends/
│       │   ├── base.py             # InputBackend 抽象接口与能力声明
│       │   ├── dry_run.py          # 模拟演练后端（跨平台可测，支持虚拟时钟快进测试）
│       │   └── win32/
│       │       ├── ctypes_defs.py  # Win32 结构体、常量、DPI、高精度计时器与坐标归一化工具
│       │       ├── uac.py          # 管理员权限检测、目标窗口提权(UIPI)探测与 runas 提权重启
│       │       ├── window.py       # HWND 查找、子窗口定位、客户区坐标换算、窗口状态检查
│       │       ├── send_input.py   # 系统级 SendInput 实现
│       │       ├── win_message.py  # 窗口消息级 PostMessage/SendMessage 实现
│       │       ├── hotkey.py       # 全局急停与录制热键监听
│       │       └── hook_recorder.py # Win32 WH_MOUSE_LL / WH_KEYBOARD_LL 低级钩子录制器
│       ├── recorder/
│       │   ├── base.py             # RecorderBackend 协议、RawInputEvent 模型与 MockRecorder
│       │   ├── compiler.py         # 原始事件清洗、采样抽稀与动作归并（生成 Workflow Steps）
│       │   ├── session.py          # 录制会话管理（开始/暂停/继续/停止、热键与窗口过滤）
│       │   └── codegen.py          # Workflow / 录制步骤导出为独立可读 Python (.py) 脚本
│       ├── orchestrator/
│       │   ├── engine.py           # 编排执行引擎（顺序/循环/延时/条件等待/倍速/暂停/恢复/取消）
│       │   ├── scheduler.py        # 定时与周期任务调度器（时间点/延迟/间隔/Cron）
│       │   └── serializer.py       # 流程方案 JSON/YAML 校验与导入导出
│       ├── cli/
│       │   ├── main.py             # Typer 主入口、全局选项(--json/--dry-run/--timeout-s)与退出码映射
│       │   ├── actions.py          # windows / mouse / key / wait 原子子命令
│       │   ├── workflow_cmd.py     # run / validate / schedule / record / export-py 子命令
│       │   └── meta_cmd.py         # schema / guide / gui 自描述与启动子命令
│       └── gui/
│           ├── app.py              # PySide6 启动入口与主题配置
│           ├── main_window.py      # 主窗口布局与状态栏
│           ├── widgets/
│           │   ├── settings_panel.py   # 设置界面：目标窗口列表选择/搜索/绑定/高亮验证、模式、热键与延时默认配置
│           │   ├── workflow_list.py    # 左侧流程列表
│           │   ├── step_editor.py      # 中间步骤编排表（增删改/排序/嵌套循环）
│           │   ├── property_panel.py   # 右侧参数面板（后端模式/移动/延时/间隔/定时）
│           │   ├── recorder_bar.py     # 录制选项配置、置顶迷你录制条与录制结果预览
│           │   ├── window_picker.py    # 准星窗口与坐标实时拾取器（与设置界面选中窗口联动）
│           │   ├── schedule_panel.py   # 定时触发任务管理面板
│           │   └── log_console.py      # 底部实时执行日志与控制栏
│           └── workers.py          # QThread / 信号桥接，避免阻塞 UI
├── tests/
│   ├── unit/                       # 延时/节拍、轨迹、Schema、API、录制归并、脚本生成、编排器、调度器单测
│   ├── cli/                        # Typer CliRunner 全命令、stdin 管道、--json 与退出码测试
│   └── win32_mock/                 # SendInput/PostMessage/Hook ctypes 构造参数验证
└── scripts/
    └── build_windows.ps1           # PyInstaller 打包脚本（含 GUI 与 CLI 入口）
```

### 2. 核心 API 设计草案

- **输入模式与目标**：
  - `InputMode.SYSTEM_SEND_INPUT`（前台真实系统输入）
  - `InputMode.WINDOW_MESSAGE`（后台窗口消息，绑定 `WindowTarget(hwnd / title_regex / class_name / process_name / child_path)`）
  - `CoordSpace`: `SCREEN_ABSOLUTE`、`VIRTUAL_SCREEN`、`WINDOW_CLIENT`、`RELATIVE`
- **延时与等待 API（`DelayAPI` / `core/timing.py`）**：
  - `wait_ms(ms, high_precision=False)` / `wait_s(seconds)`：可随时被急停或暂停打断的固定延时；
  - `wait_random(min_ms, max_ms, distribution="uniform" | "gaussian", mean_ms=None, std_ms=None)`：区间随机延时（均匀或截断正态分布）；
  - `wait_until(target_dt | "HH:MM:SS.fff", high_precision=True)`：精准等待到目标墙钟时间点；
  - `pacer(interval_ms, jitter_ms=0, compensate_drift=True)`：`with client.pacer(...) as p: p.wait_next()`，扣除上一步动作执行耗时实现无漂移节拍；
  - `wait_for_window(target, state="exists" | "visible" | "active", timeout_ms=10000, poll_ms=100)`：窗口状态条件等待；
  - `wait_for_key(key, timeout_ms=None)`：等待人工按键触发继续；
  - `wait_for(predicate, timeout_ms=10000, poll_ms=50)`：Python SDK 通用条件等待；
  - `DelayPolicy(speed_scale=1.0, step_gap_ms=0, step_gap_jitter_ms=0)`：全局倍速与步骤默认间隔；所有操作步骤统一支持 `delay_before_ms` / `delay_after_ms`。
- **移动与鼠标 API**：
  - `move_to(x, y, profile=MoveProfile(kind="bezier", duration_ms=250, easing="ease_in_out", jitter_px=2))`
  - `move_relative(dx, dy, profile=...)`
  - `click(pos=None, button="left", count=1, hold_ms=40, click_gap_ms=80, move_profile=..., delay_before_ms=0, delay_after_ms=0)`
  - `mouse_down(button)` / `mouse_up(button)` / `drag(start, end, button="left", duration_ms=300, move_profile=...)`
  - `scroll(delta, orientation="vertical", steps=1, interval_ms=0)`
  - `interval_click(pos, button="left", interval_ms=500, jitter_ms=50, count=None, duration_s=None, compensate_drift=True, move_profile=...)`
  - `schedule_click(pos, trigger=AtTime(...) | Delay(...) | Interval(...) | Cron(...), action=...)`
- **键盘 API**：
  - `key_down(key, use_scancode=True)` / `key_up(key)` / `key_tap(key, hold_ms=40)`
  - `hotkey(["ctrl", "c"], hold_ms=40)`
  - `type_text(text, interval_ms=20, jitter_ms=0, use_unicode=True)`
  - `interval_key(key, interval_ms=300, jitter_ms=30, count=None, duration_s=None, compensate_drift=True)`
- **录制与脚本生成 API**：
  - `RecordingOptions(record_mouse_move="endpoints_and_drag" | "sampled_path" | "none", sample_interval_ms=25, min_move_px=5, record_keyboard=True, merge_hotkeys=True, merge_double_click_ms=300, include_delays=True, min_delay_ms=30, max_delay_ms=None, ignore_injected=True, ignore_app_hwnd=..., target_window=None)`
  - `RecorderSession.start() / pause() / resume() / stop() -> RecordingResult`
  - `EventCompiler.compile(raw_events, options) -> Workflow`
  - `PythonScriptGenerator.generate(workflow) -> str`（生成基于 `InputClient` 的独立可读 `.py` 脚本）
- **编排 API**：
  - `Workflow` 包含 `steps: list[Step]`、`default_backend`、`default_target`、`delay_policy`、`failsafe_config`、`triggers`。
  - 支持步骤类型：`MoveStep`、`ClickStep`、`DragStep`、`ScrollStep`、`KeyStep`、`HotkeyStep`、`TypeTextStep`、`IntervalClickStep`、`IntervalKeyStep`、`WaitStep`（固定/随机/正态/时间点对齐）、`WaitWindowStep`、`WaitKeyStep`、`LoopStep`。

### 3. 命令行（CLI）与 AI 集成规范草案

- **统一约定**：
  - 入口：`win-sim <subcommand> ...`（等价 `python -m win_input_sim <subcommand> ...`）。
  - 通用选项：`--json`（输出单行/格式化 JSON 到 `stdout`，过程日志输出到 `stderr`）、`--dry-run`（无副作用演练）、`--timeout-s <秒>`（防止脚本挂死）、`--mode system|message`、`--hwnd / --window-title / --window-class`。
  - 标准退出码：`0` 成功；`2` 参数或 Schema 校验失败；`3` 目标窗口未找到；`4` 权限/UIPI 不足；`5` 条件等待或总执行超时；`130` 急停热键或 `Ctrl+C` 中断。
- **核心子命令一览**：
  - `win-sim schema [--format json-schema]`：输出 `Workflow` 的完整 JSON Schema，供 AI 准确生成编排文件。
  - `win-sim guide [--format markdown|json]`：输出面向 AI 与脚本编写者的命令速查与最小可运行示例。
  - `win-sim windows list [--title ...] [--process ...] [--json]`：探测当前窗口清单（`hwnd`、标题、类名、PID、客户区坐标与尺寸）。
  - `win-sim mouse move|click|drag|scroll|interval-click ...`：单步鼠标动作命令（支持轨迹、按压时长、前后置延时与间隔抖动）。
  - `win-sim key tap|hotkey|type|interval-key ...`：单步键盘动作命令。
  - `win-sim wait [--ms N | --random MIN..MAX | --until HH:MM:SS.fff | --window-title ...]`：命令行延时与条件等待。
  - `win-sim validate <file | -> [--json]`：校验 JSON/YAML 编排合法性并返回精确字段错误。
  - `win-sim run <file | -> [--dry-run] [--speed 1.0] [--timeout-s 60] [--json]`：执行编排文件或直接从 `stdin` 管道执行 AI 生成的内联编排。
  - `win-sim schedule run <file> [--at ... | --delay-s ... | --interval-s ... | --cron ...]`：按定时计划运行编排。
  - `win-sim record --out <workflow.json> [--py-out <script.py>] [...]`：命令行启动脚本录制并输出编排与 Python 脚本。
  - `win-sim export-py <file | -> --out <script.py>`：将编排转换为独立可执行 `.py` 脚本。
  - `win-sim gui [file]`：启动桌面界面并可选加载指定编排文件。

## 任务清单

| 编号 | 任务 | 状态 | 验收标准 | 验证结果 |
| --- | --- | --- | --- | --- |
| 1 | 确认项目约束并初始化工程脚手架 | 已完成 | 确认仓库目录、Python 版本（3.12）、GUI 框架（PySide6）；创建 `pyproject.toml`（注册 `win-sim` 脚本入口）、目录结构、`pytest`/`ruff` 配置、Git 远程 `origin` 与基础日志模块；在当前环境可运行 `pytest` 空跑通过。 | 已通过：仓库初始化于 `/Users/gamesir/projects/win-input-simulator` 并绑定 `origin=https://github.com/jlzan1314/win-input-simulator.git`，`.venv` 依赖安装完成，`test_smoke.py` 与 `ruff` 通过。 |
| 2 | 定义数据模型、后端抽象接口与 Dry-Run 后端 | 已完成 | 完成 `CoordSpace`、`InputMode`、`WindowTarget`、`MoveProfile`、`DelayPolicy`、`RecordingOptions`、`RawInputEvent`、鼠标/键盘/延时/条件等待/控制流 `Step` 及 `Workflow` 的 Pydantic 模型、JSON Schema 导出与版本号校验；定义 `InputBackend`、`RecorderBackend`、`AppConfig` 持久化；实现 `DryRunBackend`（含可注入 `VirtualClock`）。 | 已通过：`tests/unit/test_models_and_dry_run.py`（4 项全部通过）。 |
| 3 | 实现延时等待 API、移动轨迹算法与高层鼠键操作 API | 已完成 | 实现 `core/timing.py`（可中断固定/随机/正态延时、时间点对齐、漂移补偿节拍器 `Pacer`、窗口/按键/断言条件等待与 `DelayPolicy`）；实现 `core/motion.py`（瞬移/线性/贝塞尔/缓动/抖动）；实现 `InputClient` 与防卡键状态追踪器。 | 已通过：`tests/unit/test_timing_motion_api.py`（8 项全部通过，含真实时钟毫秒级取消、暂停不丢时间、节拍无漂移与 LIFO 防卡键释放验证）。 |
| 4 | 实现 Win32 系统级输入与窗口消息双后端 | 已完成 | 基于 `ctypes` 完成 Per-Monitor DPI V2、多屏虚拟桌面归一化、`uac.py`（管理员检测/UIPI 探测/`ShellExecuteW("runas")` 提权重启）、`SendInputBackend`、`WindowMessageBackend` 与 `window.py`（枚举/子窗口/高亮边框）；完成 Mock 单测并编写 Windows 实机冒烟脚本。 | 已通过（本地 Mock + 脚本就绪）：`tests/win32_mock/test_win32_backends.py`（5 项全部通过）；`scripts/windows_smoke_test.py` 已就绪，待 Windows 实机复验。 |
| 5 | 实现脚本录制引擎、事件归并编译器与 Python 脚本导出 | 已完成 | 实现 `Win32HookRecorder`（独立消息泵与极短队列回调防钩子超时）与 `MockRecorderBackend`；实现 `EventCompiler`（轨迹抽稀、单击/双击/长按/拖拽/滚轮/组合键/延时归并与窗口客户区换算）；实现 `PythonScriptGenerator` 导出独立 `.py` 脚本。 | 已通过：`tests/unit/test_recorder_and_codegen.py`（3 项全部通过，含导出 `.py` 的 `ast.parse` 与子进程 `--dry-run` 实跑通过）。 |
| 6 | 实现编排执行引擎与定时调度器 | 已完成 | 实现 `WorkflowEngine`（顺序/嵌套循环/各类延时与条件等待/全局倍速与步骤间隔/单步试跑/暂停恢复/急停/超时/前台输入互斥锁）与 `WorkflowScheduler`（时间点/延迟/间隔/Cron 与防重入）；完成 JSON/YAML 校验序列化。 | 已通过：`tests/unit/test_orchestrator_and_scheduler.py`（4 项全部通过）。 |
| 7 | 实现安全护栏与全局热键（急停与录制控制） | 已完成 | 实现 `SafetyController`（取消令牌、已按下键自动 LIFO 清理、可选急停角检测）与 `GlobalHotkeyManager`（Win32 `RegisterHotKey` 独立消息线程，非 Windows 优雅降级）。 | 已通过：`test_timing_motion_api.py` 与 `test_win32_backends.py` 已验证热键解析、中断延迟、急停角与防卡键释放。 |
| 8 | 实现 AI 友好命令行（CLI）与命令说明文档 | 已完成 | 基于 Typer 实现 `win-sim` 全套子命令（`windows`/`mouse`/`key`/`wait`/`validate`/`run`/`schedule`/`record`/`export-py`/`schema`/`guide`/`gui`），支持 `--json`、`--dry-run`、`--timeout-s`、`stdin` 管道与标准退出码（`0`/`2`/`3`/`4`/`5`/`130`）；编写 `docs/cli-reference.md` 与 `docs/ai-scripting-guide.md`。 | 已通过：`tests/cli/test_cli_commands.py`（4 项全部通过），`.venv/bin/win-sim --help` 与 `version` 验证通过。 |
| 9 | 实现桌面 GUI 主框架、启动提权提示与步骤编排器 | 已完成 | 使用 PySide6 实现 `MainWindow`、`AdminElevationDialog`（启动管理员检测与 UAC `runas` 重启引导）、`SettingsPanel`（运行窗口列表搜索/选中绑定/子窗口/高亮确认/连通性测试/持久化自动重绑）、`StepEditorWidget`、`PropertyPanel` 与实时日志台。 | 已通过（无头 Qt 冒烟）：`QT_QPA_PLATFORM=offscreen .venv/bin/pytest tests/unit/test_gui_smoke.py`（2 项全部通过，验证提权对话框、设置选窗持久化、步骤编辑与后台线程运行）。 |
| 10 | 实现脚本录制 GUI、窗口拾取器与定时任务面板 | 已完成 | 实现 `RecordingOptionsDialog`、`MiniRecorderBar`（置顶悬浮条）、`RecordingPreviewDialog`、`WindowPickerDialog`（实时拾取回填设置窗口或步骤坐标）与 `SchedulePanel`（定时任务总览与启停管理）。 | 已通过：`MainWindow` 集成与模块导入/静态检查通过（Windows 真实钩子录制与准星拾取待 Windows 实机验收）。 |
| 11 | 编写架构与限制文档、Windows 打包脚本与实机验收清单 | 进行中（待 Windows 实机验收） | 输出 `docs/architecture.md`、`docs/windows-limitations.md`、`scripts/build_windows.ps1`、`scripts/windows_smoke_test.py` 与更新 `README.md`；在 Windows 10/11 实机执行启动提权、选窗高亮、后台消息、录制回放、急停热键与 PyInstaller `.exe` 打包验收。 | 文档、打包脚本与冒烟脚本已全部完成；受限于当前主机为 macOS，Windows 10/11 实机运行与 `.exe` 打包验收待目标 Windows 环境执行。 |

## 变更记录

- 2026-12-01：创建初始项目计划，完成架构拆分、API 草案与分阶段任务清单。
- 2026-12-01：根据用户要求新增「脚本录制功能」至一期范围，补充 Win32 低级钩子录制器（`WH_MOUSE_LL` / `WH_KEYBOARD_LL`）、事件清洗与动作归并编译器（`EventCompiler`）、独立 Python 脚本导出器（`PythonScriptGenerator`）、录制控制热键与 GUI 迷你录制条/预览面板，并相应更新目录结构、API 草案、任务清单与待确认项。
- 2026-12-01：根据用户要求细化并补充独立「延时与等待 API」模块（`core/timing.py`），新增可中断高精度固定延时、均匀/截断正态随机延时、时间点对齐等待（`wait_until`）、漂移补偿节拍器（`Pacer`）、窗口/按键/自定义条件等待、全局延时策略（`DelayPolicy`）以及动作步骤前后置延时设计。
- 2026-12-01：根据用户要求将命令行（CLI）提升为一等公民能力并面向 AI 脚本编排优化，新增 `cli/` 子模块（基于 Typer 的 `win-sim` 全套子命令、`--json`/`--dry-run`/`--timeout-s`/`stdin` 管道、自描述 `schema`/`guide` 与标准退出码）、`docs/cli-reference.md` 与 `docs/ai-scripting-guide.md`，并在任务清单中新增任务 8（共 11 项任务）。
- 2026-12-01：根据用户要求明确「不做浸入式（侵入式）点击」约束，在「范围-不包含」中明确排除 DLL 注入、进程内存读写、目标进程 Hook 与内核驱动。
- 2026-12-01：根据用户要求新增两项桌面体验规范：（1）设置界面内置目标窗口选择器（`settings_panel.py` + `core/config.py`）；（2）启动时超级管理员权限检测与 UAC 提权重启引导（`backends/win32/uac.py` + `admin_dialog.py`）。
- 2026-12-01：按用户指令「那就按照计划开发」并关联远程 `https://github.com/jlzan1314/win-input-simulator.git`，将计划迁移至仓库内 `docs/plans/win-input-simulator.md`，完成任务 1–10 全部代码与测试落地及任务 11 文档与打包脚本交付。
- 2026-12-01：根据用户要求新增 GitHub Actions 自动编译与发布流水线（`.github/workflows/release-windows.yml`）并增强 `scripts/build_windows.ps1` 自动打 `.zip` 发布包与 `SHA256SUMS.txt`，支持推送 `main` / 手动触发上传 Artifact 以及推送 `v*` 标签自动发布 GitHub Release 供直接下载。
- 2026-12-01：根据用户要求「界面设置要易用」全面升级 PySide6 桌面交互：新增 Fluent 浅色主题（`gui/theme.py`）；重构 `SettingsPanel` 为可滚动卡片布局，支持双击窗口即绑定、高亮已绑定卡片、中文通俗模式单选、倍速/热键快捷预设与修改自动保存；重构 `PropertyPanel` 为全部 13 种步骤类型的纯可视化表单编辑（原始 JSON 收纳至可选折叠区）；在主工具栏增加一键「常用模板」菜单。

## 阻塞与待确认

1. **Windows 10/11 实机验收与 `.exe` 打包**：
   - 当前开发主机为 macOS，已完成全部核心模块、Win32 `ctypes` 参数构造 Mock 测试、CLI 自动化测试与 PySide6 无头界面冒烟测试；但真实 Win32 `SendInput` / `PostMessageW` / `SetWindowsHookExW` / `RegisterHotKey` / UAC `runas` 重启及 PyInstaller 打包需在 Windows 10/11 实机执行。
   - 解除条件：在 Windows 10/11 机器拉取代码后按 [windows-limitations.md](../windows-limitations.md) 第 6 节执行实机验收清单与 `.\scripts\build_windows.ps1`。

## 最终验证

- 代码规范检查：`.venv/bin/ruff check src tests scripts` → `All checks passed!`
- 自动化测试套件：`QT_QPA_PLATFORM=offscreen .venv/bin/pytest -v` → `31 passed in 14.87s`（覆盖数据模型/配置/Dry-Run、延时/节拍/轨迹/API、Win32 ctypes Mock、录制归并/Python 代码生成及子进程 Dry-Run 实跑、编排引擎/调度器、CLI 全子命令与退出码、PySide6 GUI 提权对话框/设置选窗绑定/流程运行）。
- CLI 入口冒烟：`.venv/bin/win-sim version` 与 `.venv/bin/win-sim --help` 正常输出全部子命令。
- 未覆盖项：Windows 10/11 实机 Win32 API 真实副作用验收与 PyInstaller `.exe` 构建（已提供 `scripts/windows_smoke_test.py` 与 `scripts/build_windows.ps1`）。
