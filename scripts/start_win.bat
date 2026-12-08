@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion

set "ROOT_DIR=%~dp0.."
set "BACKEND_DIR=%ROOT_DIR%\backend"
set "VENV_DIR=%BACKEND_DIR%\.venv"
set "PORT=8787"

echo ============================================
echo   MediaArker - Windows 一键启动脚本
echo ============================================

where python >nul 2>nul
if errorlevel 1 (
    echo [错误] 未检测到 Python，请先安装 Python 3.11 及以上版本。
    pause
    exit /b 1
)

if not exist "%VENV_DIR%\Scripts\python.exe" (
    echo [1/3] 首次运行，正在创建 Python 虚拟环境...
    python -m venv "%VENV_DIR%"
    if errorlevel 1 (
        echo [错误] 虚拟环境创建失败。
        pause
        exit /b 1
    )
    echo [2/3] 正在安装后端依赖...
    "%VENV_DIR%\Scripts\python.exe" -m pip install --upgrade pip
    "%VENV_DIR%\Scripts\python.exe" -m pip install -e "%BACKEND_DIR%"
    if errorlevel 1 (
        echo [错误] 依赖安装失败，请检查网络或配置 pip 镜像源。
        pause
        exit /b 1
    )
)

echo [3/3] 正在启动 MediaArker 服务（就绪后自动打开浏览器）: http://127.0.0.1:%PORT%
start "" /b "%VENV_DIR%\Scripts\python.exe" "%ROOT_DIR%\scripts\open_browser_when_ready.py" %PORT%
cd /d "%BACKEND_DIR%"
"%VENV_DIR%\Scripts\uvicorn.exe" app.main:app --host 127.0.0.1 --port %PORT% --no-use-colors
endlocal
