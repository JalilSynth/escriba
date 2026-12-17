@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
title Escriba - instalación
echo.
echo ==========================================
echo   Escriba - instalación
echo ==========================================
echo.

rem ---------------------------------------------------------------- 1. Python
set "PY="
py -3.12 -c "import sys" >nul 2>&1 && set "PY=py -3.12"
if not defined PY py -3.11 -c "import sys" >nul 2>&1 && set "PY=py -3.11"
if not defined PY python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1 && set "PY=python"
if not defined PY goto :sin_python

echo Usando: %PY%
%PY% --version
%PY% -c "import sys; sys.exit(0 if sys.version_info < (3, 13) else 1)" >nul 2>&1 || echo AVISO: se recomienda Python 3.11 o 3.12 (algunos paquetes de audio pueden no tener versión para 3.13+).
echo.

rem ---------------------------------------------------------------- 2. Entorno virtual
if exist ".venv\Scripts\python.exe" goto :venv_ok
echo Creando entorno virtual en .venv ...
%PY% -m venv .venv
if errorlevel 1 goto :error
:venv_ok
set "VPY=%~dp0.venv\Scripts\python.exe"

rem ---------------------------------------------------------------- 3. Paquetes
echo Instalando dependencias (puede tardar unos minutos la primera vez) ...
"%VPY%" -m pip install --upgrade pip
"%VPY%" -m pip install -r requirements.txt
if errorlevel 1 goto :error

echo.
set "RESP="
set /p RESP="¿Instalar la ventana compacta siempre encima (pywebview)? [S/n] "
if /i not "%RESP%"=="n" "%VPY%" -m pip install "pywebview>=5.0"

rem GPU NVIDIA (opcional): faster-whisper necesita cuBLAS y cuDNN 9 para CUDA 12
where nvidia-smi >nul 2>&1
if errorlevel 1 goto :sin_gpu
echo.
echo Se detectó una GPU NVIDIA. La transcripción es mucho más rápida en GPU.
set "RESP="
set /p RESP="¿Instalar las librerías de CUDA para faster-whisper (~1 GB)? [s/N] "
if /i "%RESP%"=="s" "%VPY%" -m pip install nvidia-cublas-cu12 "nvidia-cudnn-cu12>=9,<10"
:sin_gpu

rem ---------------------------------------------------------------- 4. Archivos de configuración
echo.
if not exist "config.yaml" copy /y "config.example.yaml" "config.yaml" >nul && echo Creado config.yaml
if not exist ".env" copy /y ".env.example" ".env" >nul && echo Creado .env
if not exist "perfil\perfil.md" copy /y "perfil\perfil.example.md" "perfil\perfil.md" >nul && echo Creado perfil\perfil.md  ^(llénalo con tu CV y tus historias^)
if not exist "perfil\cursos.yaml" copy /y "perfil\cursos.example.yaml" "perfil\cursos.yaml" >nul && echo Creado perfil\cursos.yaml  ^(pon tus clases y horarios^)

rem ---------------------------------------------------------------- 5. Credenciales de Claude
echo.
echo Credenciales de Claude:
echo   Opción 1 (recomendada): iniciar sesión con "ant auth login" usando tu cuenta de Claude Console.
echo   Opción 2: pegar una API key de https://console.anthropic.com en el archivo .env
where ant >nul 2>&1
if errorlevel 1 goto :sin_ant
set "RESP="
set /p RESP="¿Iniciar sesión ahora con ant auth login? [S/n] "
if /i not "%RESP%"=="n" ant auth login
goto :credenciales_fin
:sin_ant
echo   (No se encontró el comando "ant". Ver README: "Credenciales de Claude".)
set "RESP="
set /p RESP="¿Abrir .env en el Bloc de notas para pegar tu API key? [s/N] "
if /i "%RESP%"=="s" notepad ".env"
:credenciales_fin

rem ---------------------------------------------------------------- 6. Diagnóstico
echo.
rem Agrega al PATH las DLL de CUDA instaladas con pip (nvidia-cublas-cu12 / nvidia-cudnn-cu12), si existen
if exist "%~dp0.venv\Lib\site-packages\nvidia\cublas\bin" set "PATH=%~dp0.venv\Lib\site-packages\nvidia\cublas\bin;%PATH%"
if exist "%~dp0.venv\Lib\site-packages\nvidia\cudnn\bin" set "PATH=%~dp0.venv\Lib\site-packages\nvidia\cudnn\bin;%PATH%"
"%VPY%" -m escriba diagnostico
echo.
echo Listo. Ahora:
echo   1. Edita perfil\perfil.md (tu CV, historias STAR) y perfil\cursos.yaml
echo   2. Agrega tus calendarios en config.yaml (ver README)
echo   3. Doble clic en iniciar.bat
echo.
pause
exit /b 0

:sin_python
echo No se encontró Python 3.10 o superior.
echo Instala Python 3.12 (o 3.11) desde https://www.python.org/downloads/windows/
echo y marca la casilla "Add python.exe to PATH" durante la instalación.
echo Luego vuelve a ejecutar instalar.bat
pause
exit /b 1

:error
echo.
echo Hubo un error durante la instalación. Revisa los mensajes de arriba.
echo Si falla PyAudioWPatch o faster-whisper, usa Python 3.11 o 3.12 de python.org.
pause
exit /b 1
