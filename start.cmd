@echo off
rem Starts the Melopee app without a console window.
rem To run it at login: the settings (the gear above the tabs) > Start with Windows.
cd /d "%~dp0"
rem Melopee.exe is pythonw.exe under the app's own name (the app creates it on its first start)
if exist ".venv\Scripts\Melopee.exe" (
  start "" ".venv\Scripts\Melopee.exe" -m melopee %*
) else (
  start "" ".venv\Scripts\pythonw.exe" -m melopee %*
)
