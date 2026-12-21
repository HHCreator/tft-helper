@echo off
rem Uninstaller for TftHelper (TFT Helper). Shipped next to the exe as a Chinese-named .bat file.
rem Keep this file ASCII-only: cmd reads .bat files in the system code page.
rem The real work (and all Chinese messages) is in _internal\tft_helper\assets\uninstall.ps1.
setlocal
set "APPDIR=%~dp0"
set "SCRIPT=%APPDIR%_internal\tft_helper\assets\uninstall.ps1"
if not exist "%SCRIPT%" (
    echo Cannot find "%SCRIPT%".
    echo TftHelper may already be uninstalled. You can delete this folder by hand.
    pause
    exit /b 1
)
rem Leave the program folder so it can be deleted, start PowerShell on its own and close this window.
rem "%APPDIR%." avoids a trailing backslash right before the closing quote.
cd /d "%TEMP%"
start "" "%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%SCRIPT%" -AppDir "%APPDIR%." %*
exit /b 0
