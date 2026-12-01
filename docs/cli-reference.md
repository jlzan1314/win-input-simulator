# `win-sim` 命令行参考手册（CLI Reference）

`win-sim`（等价 `python -m win_input_sim`）是 `win-input-simulator` 的一等公民命令行工具，专为人工脚本与 AI 代理自动调用设计。

## 通用设计约定

- **结构化输出**：所有业务子命令均支持 `--json`，纯 JSON 结果输出到 `stdout`，过程日志与权限警告输出到 `stderr`。
- **无副作用预演**：统一支持 `--dry-run`，可在非 Windows 环境或真实执行前零风险验证编排与参数。
- **管道输入**：`validate`、`run`、`schedule run`、`export-py` 均支持传入 `-` 从 `stdin` 读取 JSON/YAML 编排。
- **默认目标继承**：未显式传入 `--hwnd` / `--window-title` / `--window-class` / `--process` 时，后台消息模式与录制模式会自动继承在 GUI 设置界面保存的默认目标窗口。
- **非阻塞权限提示**：在 Windows 非管理员权限下运行真实输入/录制子命令时，CLI 仅在 `stderr` 和 `--json` 元数据中提示权限状态，不弹窗阻塞自动化脚本；若目标窗口为提权窗口且被 UIPI 拦截，直接返回退出码 `4`。

## 标准退出码

| 退出码 | 含义 | 常见原因与建议动作 |
| --- | --- | --- |
| `0` | 成功 | 命令或编排正常完成 |
| `1` | 常规错误 | 环境不支持（如在非 Windows 上未使用 `--dry-run`）或运行时异常 |
| `2` | 参数/Schema 校验失败 | JSON/YAML 格式错误、字段缺失或取值越界，请执行 `win-sim schema` 对照 |
| `3` | 目标窗口未找到 | 窗口未启动或匹配规则过严，请执行 `win-sim windows list --json` 重新探测 |
| `4` | 权限/UIPI 不足 | 目标窗口以管理员运行而当前进程为普通权限，需以管理员身份启动 |
| `5` | 等待或执行超时 | `wait` 条件未满足或超过 `--timeout-s` 上限 |
| `130` | 中断取消 | 触发全局急停热键或 `Ctrl+C` |

---

## 子命令一览

### 1. 元数据与自描述

```bash
# 导出 Workflow 完整 JSON Schema（供 AI 准确生成编排）
win-sim schema

# 输出 AI 与命令行速查手册（markdown 或 json）
win-sim guide --format markdown
win-sim guide --format json

# 启动 PySide6 桌面编排界面（可选指定编排文件）
win-sim gui [workflow.json] [--dry-run]
```

### 2. 窗口探测（`windows`）

```bash
# 列出当前窗口清单（含 hwnd、标题、类名、PID、进程名、客户区原点与尺寸、UIPI 状态）
win-sim windows list [--title 关键字] [--process notepad.exe] [--include-invisible] [--dry-run] [--json]

# 列出指定窗口的子窗口
win-sim windows children 0x00100100 [--dry-run] [--json]
```

### 3. 单步鼠标命令（`mouse`）

```bash
# 移动鼠标（支持 instant / linear / bezier 轨迹与抖动）
win-sim mouse move 500 300 --space screen --profile bezier --duration-ms 250 --jitter-px 2 --json

# 单击 / 双击 / 后台窗口客户区点击
win-sim mouse click --x 120 --y 80 --space client --button left --count 1 --hold-ms 40 \
  --mode message --window-title "记事本" --json

# 拖拽
win-sim mouse drag --start-x 100 --start-y 100 --end-x 400 --end-y 300 --duration-ms 300 --json

# 滚轮（正值向上/右，负值向下/左）
win-sim mouse scroll -120 --orientation vertical --steps 3 --interval-ms 80 --json

# 间隔连点（支持漂移补偿与随机抖动，--count 与 --duration-s 至少指定一项）
win-sim mouse interval-click --x 500 --y 300 --interval-ms 500 --jitter-ms 50 --count 10 --json
```

### 4. 单步键盘命令（`key`）

```bash
# 单键点击（可重复）
win-sim key tap enter --hold-ms 40 --repeat 2 --repeat-gap-ms 100 --json

# 组合键
win-sim key hotkey ctrl+shift+s --hold-ms 40 --json

# Unicode 文本输入（支持中英文）
win-sim key type "Hello 世界" --interval-ms 25 --jitter-ms 5 --json

# 间隔连按
win-sim key interval-key space --interval-ms 300 --jitter-ms 30 --count 5 --json
```

### 5. 独立延时与条件等待（`wait`）

```bash
# 固定延时（可选高精度模式）
win-sim wait --ms 500 --high-precision --json

# 区间随机延时（uniform 均匀分布 / gaussian 截断正态分布）
win-sim wait --random 150..450 --dist gaussian --json

# 对齐到目标墙钟时间点
win-sim wait --until 12:00:00.000 --json

# 等待目标窗口出现 / 可见 / 激活
win-sim wait --window-title "记事本" --state visible --timeout-s 10 --json

# 等待人工按下指定按键再继续
win-sim wait --key f8 --timeout-s 30 --json
```

### 6. 编排校验、执行、定时、录制与脚本导出

```bash
# 校验 JSON/YAML 编排合法性（支持文件或 stdin '-'）
win-sim validate flow.json --json
cat flow.json | win-sim validate - --json

# 执行编排（支持 --dry-run、--speed 倍速、--timeout-s 超时保护与窗口覆盖）
win-sim run flow.json --dry-run --speed 2.0 --json
cat flow.json | win-sim run - --timeout-s 60 --mode message --window-title "记事本" --json

# 定时执行（--at / --delay-s / --interval-s / --cron）
win-sim schedule run flow.json --at "14:30:00" --json
win-sim schedule run flow.json --interval-s 10 --max-runs 5 --json
win-sim schedule run flow.json --cron "*/5 * * * *" --max-runs 3 --json

# 命令行录制并同时输出编排 JSON 与独立可执行 Python 脚本
win-sim record --out recorded.json --py-out recorded.py --duration-s 10 --window-title "记事本" --json

# 将任意编排文件导出为独立 Python 脚本
win-sim export-py flow.json --out flow.py --json
```
