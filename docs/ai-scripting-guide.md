# AI 代理自动化脚本与编排指南（AI Scripting Guide）

本文档面向 AI 编程助手与自动化代理，说明如何用 `win-sim` 安全、确定性地探测 Windows 窗口、生成编排、预演验证并执行键鼠自动化任务。

## 一、推荐 5 步执行范式

```bash
# 1. 探测当前窗口，获取准确 hwnd / process_name / class_name / client_size / uipi_blocked
win-sim windows list --json

# 2. 按需拉取最新 Workflow JSON Schema（无需靠记忆猜字段）
win-sim schema

# 3. 通过 stdin 管道校验生成的 JSON 编排（退出码 0 表示合法，2 表示字段错误）
win-sim validate - --json <<'EOF'
{
  "schema_version": "1.0",
  "name": "Notepad Background Demo",
  "default_backend": "window_message",
  "default_target": {
    "process_name": "notepad.exe",
    "class_name": "Notepad"
  },
  "delay_policy": {
    "speed_scale": 1.0,
    "step_gap_ms": 50
  },
  "steps": [
    {"type": "wait_window", "state": "exists", "timeout_ms": 5000},
    {
      "type": "click",
      "pos": {"x": 120, "y": 80, "space": "window_client"},
      "button": "left",
      "count": 1
    },
    {"type": "wait", "kind": "random", "min_ms": 80, "max_ms": 200, "distribution": "gaussian"},
    {"type": "type_text", "text": "Hello from AI", "interval_ms": 20}
  ]
}
EOF

# 4. 始终先 --dry-run 演练，确认步骤计数与坐标无误
win-sim run flow.json --dry-run --json

# 5. 真实执行，务必带 --timeout-s 防止条件等待挂死
win-sim run flow.json --timeout-s 60 --json
```

## 二、常见场景模板

### 1. 后台窗口消息定时连点（不抢占真实鼠标）
```json
{
  "schema_version": "1.0",
  "name": "Background Interval Click",
  "default_backend": "window_message",
  "default_target": {
    "process_name": "demo_app.exe",
    "class_name": "DemoAppMainWnd"
  },
  "steps": [
    {
      "type": "interval_click",
      "pos": {"x": 200, "y": 150, "space": "window_client"},
      "button": "left",
      "interval_ms": 500,
      "jitter_ms": 40,
      "count": 20,
      "compensate_drift": true
    }
  ]
}
```

### 2. 类人轨迹移动 + 整点触发点击
```json
{
  "schema_version": "1.0",
  "name": "On-the-Hour Click",
  "default_backend": "system_send_input",
  "steps": [
    {"type": "wait", "kind": "until", "until": "12:00:00.000", "high_precision": true},
    {
      "type": "click",
      "pos": {"x": 960, "y": 540, "space": "screen_absolute"},
      "move_profile": {
        "kind": "bezier",
        "duration_ms": 220,
        "easing": "ease_in_out",
        "jitter_px": 2
      }
    }
  ]
}
```

### 3. 在 Python 脚本中直接调用 SDK
```python
from win_input_sim.backends.factory import create_backend
from win_input_sim.core.api import InputClient
from win_input_sim.core.models import CoordSpace, InputMode, MoveKind, MoveProfile, Point, WindowTarget

backend = create_backend(InputMode.WINDOW_MESSAGE, dry_run=False)
target = WindowTarget(process_name="notepad.exe", class_name="Notepad")

with InputClient(backend, default_target=target) as client:
    client.wait_for_window(timeout_ms=5000)
    client.click(Point(x=100, y=80, space=CoordSpace.WINDOW_CLIENT))
    client.wait_random(100, 250, distribution="gaussian")
    client.type_text("Automated via Python SDK", interval_ms=20)
```

## 三、AI 排错与权限处理规则

- 当 `win-sim windows list --json` 显示目标窗口 `"uipi_blocked": true` 或命令返回退出码 `4` 时，说明目标窗口以管理员权限运行而当前终端为普通权限；此时应提示用户以管理员终端运行，**禁止**尝试绕过系统权限或使用侵入式注入。
- 始终在真实执行前使用 `validate` + `--dry-run` 检查，并设置合理的 `--timeout-s`。
- 需要将编排沉淀为可脱离 JSON 单独维护的 Python 代码时，执行 `win-sim export-py flow.json --out flow.py`。
