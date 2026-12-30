@echo off
rem Liga a plataforma e abre a tela no navegador.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\dev.ps1 up -Open
if errorlevel 1 (
  echo.
  echo Nao foi possivel iniciar. Veja a mensagem acima.
  pause
)
