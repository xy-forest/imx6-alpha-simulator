@echo off
setlocal
cd /d "%~dp0"
set "ALPHA_WIN=build\windows-x86_64"
if not exist "%ALPHA_WIN%\qemu\qemu-system-arm.exe" goto missing
if not exist "%ALPHA_WIN%\python\python.exe" goto missing
"%ALPHA_WIN%\python\python.exe" tools\board_app.py --qemu "%ALPHA_WIN%\qemu\qemu-system-arm.exe" --image "build\images\alientek-desktop.img"
if errorlevel 1 pause
exit /b %errorlevel%
:missing
echo Extract the complete IMX6-Alpha Windows package before starting it.
pause
exit /b 1
