@echo off
REM ============================================================
REM  Trabajador de IA de PCWILD (T3)
REM  Doble clic para arrancar; procesa la cola pendiente y se
REM  queda vigilando (consulta cada 5 s). Cierra la ventana o
REM  presiona Ctrl+C para detenerlo.
REM ============================================================
cd /d "%~dp0"

set TOKEN=
for /f "tokens=2 delims==" %%a in ('findstr /B "WORKER_TOKEN=" .env') do set TOKEN=%%a

if "%TOKEN%"=="" (
    echo No encontre WORKER_TOKEN en .env — revisa el archivo.
    pause
    exit /b 1
)

echo Cargando modelos (CPU)... la primera vez tarda un poco.
C:\Users\HUAWEI\.conda\envs\Yolov\python.exe -u scripts\trabajador.py --token %TOKEN%
pause
