@echo off
chcp 65001 >nul
title Autotrader
cd /d "%~dp0"

rem ---- 1) Encontrar o Python (gratis) ----
set "PY="
py -3 --version >nul 2>nul && set "PY=py -3"
if not defined PY python --version >nul 2>nul && set "PY=python"
if not defined PY (
  echo Python nao encontrado. Instalando o Python 3.12 gratuito pelo winget...
  winget install -e --id Python.Python.3.12 --accept-source-agreements --accept-package-agreements
  echo.
  echo Python instalado. Feche esta janela e de dois cliques em "Abrir Autotrader" de novo.
  echo Se o winget nao existir, baixe em https://www.python.org/downloads/ e marque "Add python.exe to PATH".
  pause
  exit /b 1
)

rem ---- 2) Primeira vez: ambiente isolado e dependencias (1 a 3 minutos) ----
if not exist ".venv\Scripts\python.exe" (
  echo Preparando o Autotrader pela primeira vez. Isso leva de 1 a 3 minutos...
  %PY% -m venv .venv || goto :erro
)
if not exist ".venv\instalado-v3.ok" (
  ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements.txt || goto :erro
  rem Opcional: pacote do MetaTrader 5 para forex em conta demo (so Windows). Falha nao impede o app.
  ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q MetaTrader5 >nul 2>nul
  echo ok> ".venv\instalado-v3.ok"
  powershell -NoProfile -ExecutionPolicy Bypass -Command "$d=[Environment]::GetFolderPath('Desktop'); $s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d 'Autotrader.lnk')); $s.TargetPath='%~dp0Abrir Autotrader.bat'; $s.WorkingDirectory='%~dp0'; $s.Save()" >nul 2>nul
  echo Atalho "Autotrader" criado na Area de Trabalho.
)
if not exist "config.yaml" copy /y "config.example.yaml" "config.yaml" >nul

rem ---- 3) Abrir o painel no navegador ----
echo.
echo Abrindo o Autotrader no navegador. Deixe esta janela aberta; feche-a para encerrar.
".venv\Scripts\python.exe" -m autotrader --config config.yaml serve --open
if errorlevel 1 goto :erro
exit /b 0

:erro
echo.
echo Algo deu errado. Tire um print desta janela e envie para o suporte.
pause
exit /b 1
