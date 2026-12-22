@echo off
rem Spare way to start the app. The usual way is the desktop icon.
cd /d "%~dp0"
where pyw >nul 2>nul
if errorlevel 1 goto nopython
powershell -NoProfile -ExecutionPolicy Bypass -File make_shortcut.ps1 >nul
start "" pyw -3 launcher.pyw
exit /b

:nopython
chcp 65001 >nul
echo   Не найден Python. Установите его с python.org и запустите этот файл снова.
pause
exit /b 1