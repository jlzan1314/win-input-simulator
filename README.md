# win-input-simulator (`win-sim`)

Windows 10/11 **非侵入式**鼠标移动点击、键盘按键模拟、脚本录制、延时编排、AI 友好命令行与 PySide6 桌面工具。

> 严格仅使用 Windows 标准公开用户态 API（`SendInput`、`PostMessageW`/`SendMessageW`、`EnumWindows`、`SetWindowsHookExW`、`RegisterHotKey`、`ShellExecuteW`），**不做任何 DLL 注入、内存读写或内核驱动**。

## 核心能力

- **双模式输入模拟**：
  - `system_send_input`：系统级前台输入，支持多屏虚拟桌面归一化、Per-Monitor DPI V2、扫描码、扩展键与 Unicode 中英文输入。
  - `window_message`：后台窗口消息投递，绑定目标 `HWND` 及子窗口，支持客户区相对坐标换算与 UIPI 权限探测。
  - `dry_run`：跨平台无副作用演练与测试后端（macOS/Linux 可直接开发与测试）。
- **完整动作、延时与节拍 API（`InputClient`）**：
  - 移动：瞬移 / 线性 / 三次贝塞尔曲线 + 缓动 + 端点衰减抖动。
  - 鼠键：单/双/多击、长按、拖拽、横纵滚轮、单键、组合键、文本输入、间隔连点/连按。
  - 延时与等待：可中断高精度固定延时、均匀/截断正态随机延时、时间点对齐（`wait_until`）、漂移补偿节拍器（`Pacer`）、等待窗口/按键/自定义断言、全局倍速与步骤前后置延时。
- **脚本录制与独立 `.py` 导出**：低级钩子队列化录制、自动过滤注入与自身窗口操作、归并单击/双击/长按/拖拽/滚轮/组合键/延时，一键插入编排或导出可执行 `.py` 脚本。
- **AI 友好 CLI（`win-sim`）**：统一 `--json`、`--dry-run`、`--timeout-s`、`stdin` 管道（`win-sim run -`）、自描述 `win-sim schema` / `win-sim guide` 与标准退出码（`0`/`2`/`3`/`4`/`5`/`130`）。
- **PySide6 桌面界面**：
  - Windows 启动时自动检测超级管理员权限并弹出提权引导（支持一键 UAC `runas` 重启或普通权限继续）；
  - **设置界面内置目标窗口选择器**：刷新/搜索运行中窗口、点击选中绑定、子窗口选择、高亮闪烁边框确认、连通性测试、规则持久化与重启自动重绑；
  - 可视化步骤编排、迷你置顶录制控制条、实时准星窗口/坐标拾取器、定时任务管理面板与实时执行日志。

## 快速开始

```bash
# 创建虚拟环境并安装全部依赖（含 GUI 与测试工具）
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -e ".[dev]"

# 运行全量单元测试与代码检查
.venv/bin/pytest
.venv/bin/ruff check src tests

# 查看 CLI 帮助与 AI 速查指南
.venv/bin/win-sim --help
.venv/bin/win-sim guide

# 在非 Windows 或安全预演环境下启动桌面界面
.venv/bin/win-sim gui --dry-run
```

Windows 下直接通过源码运行（无需打包 `.exe`，推荐）：
```bat
:: 首次运行会自动创建 .venv 并安装 .[gui]，随后无控制台启动界面
start.bat

:: 排查启动异常时可带控制台运行
start.bat --debug

:: 更新依赖时强制重装
start.bat --reinstall
```

Windows 下本地构建独立 `.exe`：
```powershell
pip install pyinstaller
.\scripts\build_windows.ps1
# 如需直接内嵌管理员 UAC manifest：
.\scripts\build_windows.ps1 -RequireAdmin
```

### GitHub Actions 自动编译与发布下载

仓库已内置 [release-windows.yml](.github/workflows/release-windows.yml)：
- **推送 `main` 分支或手动触发 Actions**：自动在 `windows-latest` 运行 `ruff`、`pytest`、PyInstaller 打包与 `win-sim.exe` 冒烟测试，并上传包含 `win-sim.exe`、`win-sim-gui.exe`、整包 `.zip` 与 `SHA256SUMS.txt` 的 Artifact，直接在 GitHub Actions 页面下载。
- **推送版本标签（如 `v0.1.0`）**：自动创建 GitHub Release 并挂载全部 Windows 编译产物，直接在 Releases 页面下载使用：
  ```bash
  git tag v0.1.0
  git push origin v0.1.0
  ```

## 文档导航

- [命令行参考手册（CLI Reference）](docs/cli-reference.md)
- [AI 代理自动化脚本与编排指南](docs/ai-scripting-guide.md)
- [架构与模块说明](docs/architecture.md)
- [Windows 平台限制、权限与实机验收清单](docs/windows-limitations.md)
- [项目计划与进度记录](docs/plans/win-input-simulator.md)
