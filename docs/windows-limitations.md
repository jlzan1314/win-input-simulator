# Windows 平台限制、权限说明与实机验收清单

## 1. 非侵入式边界声明

本项目严格遵守「不做浸入式（侵入式）点击」约束：
- 不使用 DLL 注入、目标进程内存读写、远程线程、API Hook 或内核级驱动（如 Interception/KMDF）。
- 所有功能均基于 Windows 标准公开用户态 API 实现。

## 2. UAC 管理员权限与 UIPI（用户界面特权隔离）

- Windows 的 **UIPI** 机制禁止普通权限进程向管理员权限进程发送 `SendInput`、`PostMessageW`、`SendMessageW` 或捕获其焦点下的全局热键。
- **GUI 启动行为**：在 Windows 上启动桌面界面时，若当前为普通权限，会弹出管理员提权引导对话框：
  - 点击 **「以管理员身份重新启动 (UAC)」**：调用 `ShellExecuteW(..., "runas", ...)` 触发系统 UAC 弹窗并原样透传启动参数；
  - 点击 **「以普通权限继续运行」**：正常进入主界面，状态栏显示当前权限状态，可随时在「设置与目标窗口」页面一键提权重启；
  - 勾选 **「下次不再提示」** 将写入配置，后续可在设置界面重新勾选恢复。
- **CLI 行为**：在非管理员终端执行真实输入/录制子命令时，CLI 仅在 `stderr` 与 `--json` 元数据中输出提权建议，**绝不弹出阻塞脚本的 UI 对话框**；若命中 UIPI 拦截，直接返回标准退出码 `4`。

## 3. 后台窗口消息（`PostMessageW`）兼容说明

- **适用良好**：标准 Win32 控件（如传统记事本 `Edit` 控件）、WPF/WinForms/Qt 桌面工具与多数常规客户端。
- **已知平台限制**：
  - 使用 DirectInput / Raw Input / 游戏引擎轮询硬件状态的程序，通常会忽略 `PostMessageW` 投递的窗口消息；
  - 部分现代 Chromium / Electron / UWP 应用在窗口最小化或失去焦点时会暂停消息渲染或要求激活窗口后才响应点击；
  - 针对此类程序，请切换至 `system_send_input` 模式（标准前台 `SendInput`），或在编排前先激活窗口。

## 4. 高 DPI 与多屏坐标

- 程序启动时自动尝试启用 **Per-Monitor DPI Awareness V2**，避免 125%/150%/200% 缩放下坐标偏移。
- `SendInput` 绝对移动统一采用 `MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK` 并按虚拟桌面矩形（支持副屏负坐标）归一化到 `[0, 65535]`。

## 5. 低级钩子（`WH_MOUSE_LL` / `WH_KEYBOARD_LL`）超时保护

- Windows 对低级钩子回调存在严格超时阈值（`LowLevelHooksTimeout`），回调阻塞过久会被系统静默摘除。
- `Win32HookRecorder` 将钩子消息泵放在独立线程，回调内仅将极简元组推入无锁 `SimpleQueue` 并立刻返回 `CallNextHookEx`，所有解码与过滤均在独立消费者线程执行。

---

## 6. Windows 10/11 实机验收清单

在目标 Windows 10/11 机器上拉取仓库并安装依赖后，按以下清单逐项验收：

1. **环境安装与单元测试**
   ```powershell
   uv venv .venv
   uv pip install --python .venv\Scripts\python.exe -e ".[dev]"
   .venv\Scripts\pytest
   ```
2. **启动管理员提权提示**
   - 普通终端执行 `win-sim gui`：确认弹出「管理员权限启动提示」对话框；
   - 点击「以管理员身份重新启动 (UAC)」，确认触发系统 UAC 并在提权后的新窗口状态栏显示「权限：超级管理员」。
3. **设置界面选窗、高亮与后台消息**
   - 打开记事本（`notepad.exe`），进入「设置与目标窗口」页点击「刷新窗口列表」；
   - 搜索并点击选中记事本窗口，点击「高亮闪烁确认」观察红色边框闪烁；
   - 点击「选中并绑定为默认目标窗口」与「连通性测试」，切换回「流程编排」确认顶部与状态栏显示已绑定窗口。
4. **实机冒烟脚本**
   ```powershell
   .venv\Scripts\python.exe scripts\windows_smoke_test.py
   ```
5. **CLI 与 AI 管道验收**
   ```powershell
   win-sim windows list --json
   win-sim schema
   win-sim mouse move 400 300 --profile bezier --duration-ms 200 --json
   win-sim wait --random 100..250 --dist gaussian --json
   ```
6. **脚本录制、急停热键与 `.exe` 打包**
   - 在 GUI 点击「● 录制脚本」进行点击、双击、拖拽、组合键操作后停止，验证预览与导出 `.py` 可执行；
   - 启动长周期连点后按 `Ctrl+Alt+F12` 验证立即急停且无卡键；
   - 执行 `.\scripts\build_windows.ps1` 构建 `dist\win-sim.exe` 与 `dist\win-sim-gui.exe` 并冒烟启动。
