@echo off
setlocal enabledelayedexpansion
chcp 65001 >nul
echo ================================================
echo   Grinder - Automatic Installation
echo ================================================
echo.

REM Check if Python 3.12 is already installed
echo [1/3] Checking for Python 3.12...
set "PYTHON_CMD=py -3.12"
!PYTHON_CMD! --version >nul 2>&1
if %errorlevel% == 0 (
    echo [OK] Python 3.12 is already installed
    !PYTHON_CMD! --version
    goto :install_libs
)

REM Download and install Python 3.12.8
echo.
echo [2/3] Python 3.12 not found. Downloading Python 3.12.8...
set PYTHON_URL=https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe
set PYTHON_INSTALLER=python-3.12.8-installer.exe

REM Download using PowerShell
powershell -Command "& {[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -Uri '%PYTHON_URL%' -OutFile '%PYTHON_INSTALLER%'}"

if not exist "%PYTHON_INSTALLER%" (
    echo [ERROR] Failed to download Python installer!
    echo.
    echo Please download manually from: %PYTHON_URL%
    echo Then run this installer again.
    pause
    exit /b 1
)

echo.
echo Installing Python 3.12.8...
echo This may take a few minutes, please wait...
echo.

REM Install Python in passive mode (shows progress bar, no user interaction needed)
REM This helps diagnoze hangs on clean systems.
"%PYTHON_INSTALLER%" /passive InstallAllUsers=0 PrependPath=1 Include_pip=1 SimpleInstall=1 AssociateFiles=0 Shortcuts=0 Include_launcher=1

if %errorlevel% neq 0 (
    echo [ERROR] Python installation failed or was cancelled!
    pause
    exit /b 1
)

REM Clean up installer
del "%PYTHON_INSTALLER%"

echo [OK] Python 3.12.8 installed successfully!

REM Ждем немного, чтобы реестр и файловая система "успокоились"
echo Finalizing installation...
timeout /t 5 /nobreak >nul

REM Пытаемся определить лучший способ запуска Питона без перезагрузки консоли
set "PYTHON_CMD=py -3.12"

!PYTHON_CMD! --version >nul 2>&1
if !errorlevel! neq 0 (
    echo [INFO] 'py' launcher not ready. Searching for python.exe in common paths...
    
    REM 1. Ищем в LOCALAPPDATA (установка для текущего пользователя)
    for /f "delims=" %%i in ('powershell -command "Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'"') do set "USER_PYTHON=%%i"
    
    if exist "!USER_PYTHON!" (
        set "PYTHON_CMD="!USER_PYTHON!""
        echo [OK] Found Python at: !USER_PYTHON!
    ) else (
        REM 2. Проверка на случай если поставили для всех пользователей в Program Files
        if exist "C:\Program Files\Python312\python.exe" (
            set "PYTHON_CMD="C:\Program Files\Python312\python.exe""
            echo [OK] Found Python at: Program Files
        ) else if exist "C:\Python312\python.exe" (
            set "PYTHON_CMD="C:\Python312\python.exe""
            echo [OK] Found Python at: C:\Python312
        ) else (
            echo [WARNING] Python executable not found in standard paths.
            echo Please try to run this script one more time from a NEW terminal.
            pause
            exit /b 1
        )
    )
)

REM Проверка пройдена, переходим к установке библиотек
:install_libs
echo.
echo [3/3] Installing required libraries...
echo ------------------------------------------------

REM Upgrade pip first
echo Upgrading pip...
%PYTHON_CMD% -m pip install --upgrade pip --quiet

REM Install requirements
echo Installing dependencies from requirements.txt...
%PYTHON_CMD% -m pip install -r requirements.txt

if %errorlevel% neq 0 (
    echo.
    echo [ERROR] Failed to install libraries!
    echo Please check your internet connection and try again.
    pause
    exit /b 1
)

echo.
echo ================================================
echo [SUCCESS] Installation complete!
echo ================================================
echo.
echo Python 3.12 is installed and configured.
echo All required libraries are installed.
echo.
echo Starting Grinder Pro Workspace in 3 seconds...
timeout /t 3 >nul
start workspace.bat
