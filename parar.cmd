@echo off
rem Desliga a plataforma. Os dados ficam guardados.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\dev.ps1 down -Infra
if errorlevel 1 (
  echo.
  echo Nao foi possivel parar tudo. Veja a mensagem acima.
  pause
)
