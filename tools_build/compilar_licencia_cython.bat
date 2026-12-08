@echo off
REM =====================================================================
REM  Compila con Cython los modulos de licencia (ver compilar_licencia_
REM  cython.py). Paso OPCIONAL antes de "npm run build:backend": si no hay
REM  compilador de C instalado, NO rompe el build, solo lo omite y el
REM  backend sigue empaquetandose en Python puro como siempre.
REM =====================================================================
setlocal

set VSWHERE=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe

if not exist "%VSWHERE%" (
  echo.
  echo   [build:cython] No se encontro Visual Studio Installer ^(vswhere.exe^).
  echo   Se omite la compilacion nativa de los modulos de licencia: el build
  echo   sigue con el backend en Python puro ^(sin este endurecimiento extra^).
  echo   Para activarlo: instala "Build Tools for Visual Studio" con el
  echo   workload "Desktop development with C++".
  echo.
  exit /b 0
)

set VSINSTALL=
for /f "usebackq tokens=*" %%i in (`"%VSWHERE%" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set VSINSTALL=%%i

if "%VSINSTALL%"=="" (
  echo.
  echo   [build:cython] No se encontro una instalacion de Visual Studio con el
  echo   workload de C++ ^(VC.Tools.x86.x64^). Se omite la compilacion nativa.
  echo.
  exit /b 0
)

call "%VSINSTALL%\VC\Auxiliary\Build\vcvars64.bat" >nul
if errorlevel 1 (
  echo   [build:cython] No se pudo inicializar el entorno de Visual Studio. Se omite.
  exit /b 0
)

set DISTUTILS_USE_SDK=1
set MSSdk=1

cd /d "%~dp0.."

if not exist "app\.venv\Scripts\python.exe" (
  echo   [build:cython] No se encontro app\.venv. Se omite la compilacion nativa.
  exit /b 0
)

app\.venv\Scripts\python.exe tools_build\compilar_licencia_cython.py
if errorlevel 1 (
  echo.
  echo   [build:cython] Fallo la compilacion nativa ^(ver el detalle arriba^).
  echo   Se omite: el backend sigue empaquetandose con estos modulos en
  echo   Python puro, igual que antes.
  echo.
  exit /b 0
)

exit /b 0
