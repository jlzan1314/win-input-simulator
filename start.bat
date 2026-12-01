@echo off
setlocal
cd /d "%~dp0"

set "VENV_DIR=%~dp0.venv"
set "VENV_PYTHON=%VENV_DIR%\Scripts\python.exe"
set "VENV_PYTHONW=%VENV_DIR%\Scripts\pythonw.exe"
set "DEPS_STAMP=%VENV_DIR%\.gui_installed"

if /i "%~1"=="--reinstall" goto :force_reinstall
if not exist "%VENV_PYTHONW%" goto :setup_venv
if not exist "%DEPS_STAMP%" goto :install_deps
goto :launch

:force_reinstall
if exist "%DEPS_STAMP%" del /f /q "%DEPS_STAMP%" >nul 2>&1
if not exist "%VENV_PYTHONW%" goto :setup_venv
goto :install_deps

:setup_venv
echo [win-input-simulator] Initializing Python virtual environment (.venv)...
set "SYS_PYTHON="
python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if not errorlevel 1 (
    set "SYS_PYTHON=python"
    goto :create_venv
)
py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if not errorlevel 1 (
    set "SYS_PYTHON=py -3"
    goto :create_venv
)
echo [ERROR] Python 3.11+ was not found in PATH.
echo Please install Python 3.11 or 3.12 from https://www.python.org/downloads/
pause
exit /b 1

:create_venv
%SYS_PYTHON% -m venv "%VENV_DIR%"
if errorlevel 1 (
    echo [ERROR] Failed to create virtual environment at "%VENV_DIR%".
    pause
    exit /b 1
)

:install_deps
echo [win-input-simulator] Installing dependencies (editable GUI mode)...
"%VENV_PYTHON%" -m pip install -e ".[gui]"
if errorlevel 1 (
    echo [ERROR] Failed to install dependencies. Check your network or pip mirror.
    pause
    exit /b 1
)
>"%DEPS_STAMP%" echo installed

:launch
if /i "%~1"=="--debug" goto :launch_debug
start "" "%VENV_PYTHONW%" -m win_input_sim.gui.app
exit /b 0

:launch_debug
"%VENV_PYTHON%" -m win_input_sim.gui.app
if errorlevel 1 pause
exit /b %errorlevel%
