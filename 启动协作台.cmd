@echo off
rem Open the collaboration desk in its own window (a second launch just focuses the open window).
rem Add "browser" as the first argument to open it in the default browser instead.
cd /d "%~dp0"
if /i "%~1"=="browser" (
  powershell -NoProfile -Command "try { (New-Object Net.Sockets.TcpClient('127.0.0.1',8785)).Close(); exit 0 } catch { exit 1 }"
  if errorlevel 1 start "" /b pythonw -m collab.server --port 8785
  timeout /t 2 /nobreak >nul
  start "" "http://127.0.0.1:8785"
  exit /b 0
)
start "" pythonw -m collab.app
