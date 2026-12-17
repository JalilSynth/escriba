@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Escriba - overlay
if not exist ".venv\Scripts\python.exe" (
  echo Primero ejecuta instalar.bat
  pause
  exit /b 1
)
rem Ventana compacta siempre encima. Escriba debe estar corriendo (iniciar.bat).
".venv\Scripts\python.exe" -m escriba overlay
if errorlevel 1 pause
