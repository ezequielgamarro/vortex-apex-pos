@echo off
REM =====================================================================
REM  GENERAR LICENCIA (uso del proveedor) — doble clic para usar.
REM ---------------------------------------------------------------------
REM  Abre el generador de licencias firmadas. Aqui pegas la huella que te
REM  envio el cliente y obtienes el codigo para mandarle por WhatsApp.
REM
REM  Te va a preguntar el TIPO de licencia:
REM    1 = mensual (con vencimiento, como antes)
REM    2 = PERPETUA (pago unico, sin vencimiento nunca para esa PC)
REM  Cada codigo que generes queda anotado en
REM  tools_licencia\registro_emisiones.csv (solo en tu PC, no se sube
REM  al repositorio) para que tengas un historial por cliente.
REM
REM  IMPORTANTE: este archivo usa tu LLAVE PRIVADA. NO lo copies nunca a
REM  la PC de un cliente. Solo debe existir en tu maquina.
REM =====================================================================
chcp 65001 >nul
cd /d "%~dp0.."

set PY=app\.venv\Scripts\python.exe

if not exist "%PY%" (
  echo.
  echo   ERROR: no se encontro el entorno virtual en %PY%
  echo   Asegurate de ejecutar este archivo desde la carpeta del proyecto.
  echo.
  pause
  exit /b 1
)

"%PY%" tools_licencia\generar_licencia.py

echo.
echo   (Podes cerrar esta ventana cuando termines.)
pause
