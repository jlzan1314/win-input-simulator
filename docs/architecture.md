# 架构与模块说明（Architecture）

## 分层设计

```text
GUI (PySide6)  /  CLI (Typer: win-sim)  /  Python SDK (InputClient)
                         │
        ┌────────────────┼────────────────┐
        ▼                ▼                ▼
 WorkflowEngine   WorkflowScheduler  RecorderSession + EventCompiler + Codegen
        │                │                │
        └────────────────┼────────────────┘
                         ▼
         core/timing.py · core/motion.py · core/safety.py · core/models.py
                         │
        ┌────────────────┼────────────────┐
        ▼                ▼                ▼
 SendInputBackend  WindowMessageBackend  DryRunBackend
 (Win32 前台输入)   (Win32 后台窗口消息)   (跨平台演练/单测)
```

## 核心设计原则

1. **严格非侵入式**：仅调用 Windows 公开用户态 API（`SendInput`、`PostMessageW`/`SendMessageW`、`EnumWindows`、`SetWindowsHookExW`、`RegisterHotKey`、`ShellExecuteW("runas")`），绝不做 DLL 注入、内存读写或内核驱动。
2. **统一契约与跨平台可测**：所有输入后端实现 `InputBackend`，录制源实现 `RecorderBackend`，时钟实现 `Clock`（含 `VirtualClock`），保证核心算法、编排引擎、调度器、CLI 与 GUI 在 macOS/Linux 与 CI 上均可离线运行完整测试。
3. **可中断时序与防卡键**：所有延时与条件等待均切片响应 `ExecutionControl`（急停毫秒级中断、暂停扣除等待时间），并通过 `InputStateTracker` 在结束/异常/急停时以 LIFO 顺序自动释放所有已按下按键与鼠标键。
4. **设置透传与自动重绑**：GUI 设置界面选中的目标窗口持久化至 `AppConfig`（`config.json`），默认透传给流程编排、脚本录制（自动转为客户区相对坐标）与 CLI，并支持目标应用重启后按「进程名 + 类名 + 标题」规则自动重绑。
