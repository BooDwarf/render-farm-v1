@echo off
setlocal
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\dev_up.ps1" %*
if errorlevel 1 (
    echo.
    echo Falha ao iniciar o ambiente local. Revise a mensagem acima.
    pause
    exit /b 1
)
endlocal
