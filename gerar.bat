@echo off
setlocal
cd /d "%~dp0"
title Gerador do LS Cleaner

echo ============================================
echo  Gerador do LS Cleaner
echo ============================================
echo.
echo [1/3] Instalando bibliotecas...
python -m pip install --upgrade pip
python -m pip install --upgrade wxPython nuitka ordered-set zstandard accessible_output2
if errorlevel 1 (
    echo ERRO ao instalar as bibliotecas. Verifique se o Python esta instalado e no PATH.
    pause
    exit /b 1
)

echo.
echo [2/3] Compilando o programa em codigo de maquina (Nuitka)...
echo Isso demora bem mais que o PyInstaller: de 5 a 20 minutos na primeira vez.
echo Usa o compilador C++ da Microsoft (Visual Studio Build Tools).
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
python -m nuitka --standalone --assume-yes-for-downloads ^
  --windows-console-mode=disable ^
  --include-package=accessible_output2 ^
  --include-package=libloader ^
  --include-package=platform_utils ^
  --output-dir=build ^
  --output-filename=LSCleaner.exe ^
  --company-name="Leandro Souza" ^
  --product-name="LS Cleaner" ^
  --file-description="LS Cleaner - limpeza segura e acessivel do computador" ^
  --copyright="Leandro Souza" ^
  --file-version=1.0.1.0 ^
  --product-version=1.0.1.0 ^
  ls_cleaner.py
if errorlevel 1 (
    echo ERRO na compilacao.
    echo Se o erro falar de compilador C, instale o Visual Studio Build Tools
    echo com a opcao "Desenvolvimento para desktop com C++".
    pause
    exit /b 1
)
mkdir dist
move "build\ls_cleaner.dist" "dist\LSCleaner" >nul
if not exist "dist\LSCleaner\LSCleaner.exe" (
    echo ERRO: o programa compilado nao foi encontrado em build\ls_cleaner.dist
    pause
    exit /b 1
)
copy /y "LEIA-ME.txt" "dist\LSCleaner\" >nul

echo.
echo [3/3] Gerando o instalador com o Inno Setup...
set "ISCC="
if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if exist "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
if "%ISCC%"=="" (
    echo Inno Setup 6 nao encontrado. O programa compilado esta em dist\LSCleaner
    echo Para gerar o instalador, abra o arquivo ls_cleaner.iss no Inno Setup.
    pause
    exit /b 0
)
"%ISCC%" ls_cleaner.iss
if errorlevel 1 (
    echo ERRO ao gerar o instalador.
    pause
    exit /b 1
)

echo.
echo Pronto! Instalador gerado na pasta "instalador".
pause
