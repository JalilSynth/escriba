@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Escriba
if not exist ".venv\Scripts\python.exe" (
  echo Primero ejecuta instalar.bat
  pause
  exit /b 1
)
rem Agrega al PATH las DLL de CUDA instaladas con pip (nvidia-cublas-cu12 / nvidia-cudnn-cu12), si existen
if exist "%~dp0.venv\Lib\site-packages\nvidia\cublas\bin" set "PATH=%~dp0.venv\Lib\site-packages\nvidia\cublas\bin;%PATH%"
if exist "%~dp0.venv\Lib\site-packages\nvidia\cudnn\bin" set "PATH=%~dp0.venv\Lib\site-packages\nvidia\cudnn\bin;%PATH%"
echo Iniciando Escriba... (cierra con Ctrl+C para guardar la minuta de la reunión en curso)
".venv\Scripts\python.exe" -m escriba iniciar %*
pause
