@echo off
chcp 936 >nul
rem 1 = 由 启动灵犀.vbs 隐藏启动（不能用真 pause）
if not defined EG2_HIDDEN set "EG2_HIDDEN=0"
title 宇之语·灵犀 - 启动
cd /d "%~dp0"

rem 如果装过 OCR 组件（install_ocr.bat），加载它的路径设置
if exist "%~dp0ocr-env.bat" call "%~dp0ocr-env.bat"

rem ============================================================
rem  宇之语·灵犀 启动脚本
rem  1. 检查运行环境与模型
rem  2. 复用本机服务，必要时在后台启动
rem  3. 服务就绪后打开灵犀窗口
rem ============================================================

set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
set "PY=%ROOT%\venv\Scripts\python.exe"
set "HF_HOME=%ROOT%\.cache\huggingface"
set "HF_HUB_CACHE=%HF_HOME%\hub"
set "HUGGINGFACE_HUB_CACHE=%HF_HOME%\hub"
set "TORCH_HOME=%ROOT%\.cache\torch"
set "TMP=%ROOT%\.cache\tmp"
set "TEMP=%ROOT%\.cache\tmp"
set "PYTHONNOUSERSITE=1"
set "PYTHONUTF8=1"

echo ============================================================
echo   宇之语·灵犀 本地服务 - 启动
echo ============================================================
echo.

if not exist "%PY%" (
  echo [错误] 还没有安装运行环境。
  echo        请先双击运行 setup.bat 完成安装。
  echo.
call :pause_or_wait
  exit /b 1
)

if not exist "%TMP%" mkdir "%TMP%"
if /i "%~1"=="embed" goto embed
if /i "%~1"=="docs" goto docs
"%PY%" "%ROOT%\app\desktop_window.py" search
goto done
:embed
"%PY%" "%ROOT%\app\desktop_window.py" embed
goto done
:docs
"%PY%" "%ROOT%\app\desktop_window.py" docs
:done
set "RC=%errorlevel%"
if not "%RC%"=="0" if not "%EG2_HIDDEN%"=="1" pause
exit /b %RC%

:pause_or_wait
if not "%EG2_HIDDEN%"=="1" pause
exit /b
