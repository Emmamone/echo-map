@echo off
chcp 65001 >nul
setlocal
title 心迹回声 · 本地预览
cd /d "%~dp0"

set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

echo ========================================
echo   心迹回声 · 本地预览（Flask）
echo ========================================
echo.

rem ---------- 1. 检查 Python ----------
set "PY_CMD="
python -c "import sys" >nul 2>nul
if not errorlevel 1 set "PY_CMD=python"
if not defined PY_CMD (
    py -3 -c "import sys" >nul 2>nul
    if not errorlevel 1 set "PY_CMD=py -3"
)
if not defined PY_CMD (
    echo [错误] 未找到可用的 Python。
    echo 请先安装 Python 3，安装时勾选 "Add Python to PATH"，然后重新双击本脚本。
    echo 下载地址：https://www.python.org/downloads/
    echo.
    pause
    exit /b 1
)
for /f "delims=" %%v in ('%PY_CMD% -V 2^>^&1') do echo [1/4] Python 可用：%%v

rem ---------- 2. 检查并安装依赖 ----------
%PY_CMD% -c "import flask, dotenv" >nul 2>nul
if errorlevel 1 (
    echo [2/4] 缺少依赖，正在安装 requirements.txt ...
    %PY_CMD% -m pip install -r requirements.txt
    if errorlevel 1 (
        echo.
        echo [错误] 依赖安装失败，服务无法启动。
        echo 常见原因：没有网络、pip 源不可访问、Python 安装不完整。
        echo 请根据上方 pip 打印的错误信息处理后，再重新双击本脚本。
        echo 也可以手动执行：%PY_CMD% -m pip install -r requirements.txt
        echo.
        pause
        exit /b 1
    )
) else (
    echo [2/4] 依赖已安装，跳过安装。
)

rem ---------- 3. 检查端口 ----------
echo [3/4] 检查 127.0.0.1:5000 是否空闲 ...
%PY_CMD% -c "import socket,sys; s=socket.socket(); s.settimeout(0.5); sys.exit(0 if s.connect_ex(('127.0.0.1',5000)) == 0 else 1)"
if not errorlevel 1 (
    echo.
    echo [错误] 5000 端口已被占用，Flask 无法启动。
    echo 请先关闭占用该端口的程序，可执行 netstat -ano ^| findstr :5000 查看占用进程。
    echo 处理完成后，重新双击本脚本即可。
    echo.
    pause
    exit /b 1
)
echo      端口空闲。

rem ---------- 4. 启动服务并自动打开浏览器 ----------
echo [4/4] 正在启动 Flask，服务就绪后会自动打开浏览器 ...
echo.

rem 后台等待器：轮询 5000 端口，连接成功后用默认浏览器打开首页，最多等 60 秒。
start "" /b %PY_CMD% -c "import socket,time,webbrowser; end=time.time()+60; ok=False; exec('while time.time()<end:\n    try:\n        socket.create_connection((\'127.0.0.1\',5000),0.5).close(); ok=True; break\n    except OSError:\n        time.sleep(0.5)'); ok and webbrowser.open('http://127.0.0.1:5000/')"

%PY_CMD% app.py
set "EXITCODE=%errorlevel%"
echo.
echo Flask 已退出（退出码 %EXITCODE%）。
echo 如果上方有报错信息，请按提示处理后重新运行本脚本。
echo 按任意键关闭窗口。
pause >nul
endlocal
