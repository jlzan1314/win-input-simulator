<#
.SYNOPSIS
    Build standalone Windows executables (win-sim.exe CLI + win-click.exe GUI) and release zip with PyInstaller.
.EXAMPLE
    .\scripts\build_windows.ps1
    .\scripts\build_windows.ps1 -RequireAdmin -Version "0.1.0"
#>
param(
    [switch]$RequireAdmin = $false,
    [switch]$OneFile = $true,
    [string]$Version = "0.1.0"
)

$ErrorActionPreference = "Stop"

$PyInstallerArgsCommon = @(
    "--noconfirm",
    "--clean",
    "--paths", "src",
    "--hidden-import", "win_input_sim.backends.win32.send_input",
    "--hidden-import", "win_input_sim.backends.win32.win_message",
    "--hidden-import", "win_input_sim.backends.win32.hook_recorder",
    "--hidden-import", "win_input_sim.backends.win32.hotkey",
    "--hidden-import", "win_input_sim.backends.win32.uac",
    "--hidden-import", "win_input_sim.backends.win32.window"
)

if ($OneFile) {
    $PyInstallerArgsCommon += "--onefile"
}

Write-Host "[1/3] Building CLI executable: win-sim.exe (lightweight, without PySide6) ..."
$CliArgs = $PyInstallerArgsCommon + @(
    "--name", "win-sim",
    "--console",
    "--exclude-module", "PySide6",
    "--exclude-module", "shiboken6",
    "--exclude-module", "win_input_sim.gui",
    "src/win_input_sim/__main__.py"
)
python -m PyInstaller @CliArgs

Write-Host "[2/3] Building GUI executable: win-click.exe ..."
$GuiArgs = $PyInstallerArgsCommon + @(
    "--name", "win-click",
    "--windowed",
    "--add-data", "src/win_input_sim/gui/assets;win_input_sim/gui/assets",
    "src/win_input_sim/gui/app.py"
)
# Ensure newer MSVCP140*.dll from PySide6 is also placed in bundle root to avoid
# ABI mismatch with older C:\Windows\System32\MSVCP140.dll (e.g. 14.36 vs 14.40+).
$PySideDir = python -c "import pathlib, PySide6; print(pathlib.Path(PySide6.__file__).parent)"
foreach ($Dll in @("MSVCP140.dll", "MSVCP140_1.dll", "MSVCP140_2.dll")) {
    $DllPath = Join-Path $PySideDir $Dll
    if (Test-Path $DllPath) {
        Write-Host "Bundling root runtime DLL: $DllPath"
        $GuiArgs += @("--add-binary", "$DllPath;.")
    }
}
if ($RequireAdmin) {
    Write-Host "Embedding requireAdministrator UAC manifest into win-click.exe"
    $GuiArgs += "--uac-admin"
}
python -m PyInstaller @GuiArgs

Write-Host "[3/3] Packaging release archive and SHA256SUMS ..."
$StageDir = Join-Path "dist" "bundle"
if (Test-Path $StageDir) {
    Remove-Item -Recurse -Force $StageDir
}
New-Item -ItemType Directory -Path (Join-Path $StageDir "docs") | Out-Null

if ($OneFile) {
    Copy-Item "dist\win-sim.exe" $StageDir
    Copy-Item "dist\win-click.exe" $StageDir
} else {
    Copy-Item -Recurse "dist\win-sim" $StageDir
    Copy-Item -Recurse "dist\win-click" $StageDir
}

Copy-Item "README.md" $StageDir
foreach ($Doc in @("cli-reference.md", "ai-scripting-guide.md", "architecture.md", "windows-limitations.md")) {
    $DocPath = Join-Path "docs" $Doc
    if (Test-Path $DocPath) {
        Copy-Item $DocPath (Join-Path $StageDir "docs")
    }
}

$Suffix = if ($RequireAdmin) { "-admin" } else { "" }
$ZipName = "win-input-simulator-v$Version-windows-x64$Suffix.zip"
$ZipPath = Join-Path "dist" $ZipName
if (Test-Path $ZipPath) {
    Remove-Item -Force $ZipPath
}
Compress-Archive -Path (Join-Path $StageDir "*") -DestinationPath $ZipPath

$HashTargets = @($ZipPath)
if ($OneFile) {
    $HashTargets += @("dist\win-sim.exe", "dist\win-click.exe")
}
$HashLines = foreach ($Target in $HashTargets) {
    $H = Get-FileHash -Algorithm SHA256 -Path $Target
    "$($H.Hash.ToLower())  $(Split-Path -Leaf $Target)"
}
$HashLines | Set-Content -Encoding UTF8 "dist\SHA256SUMS.txt"

Write-Host "Build completed:"
Get-ChildItem "dist" | Where-Object { -not $_.PSIsContainer } | Format-Table Name, Length
