@echo off
setlocal
title FitGirl Downloader - Setup
cd /d "%~dp0"

echo.
echo  FitGirl Downloader - one-time setup
echo  -----------------------------------
echo.

echo [1/5] Checking Python...
python --version >nul 2>&1
if errorlevel 1 (
    echo   Python 3 is not installed.
    echo   Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH",
    echo   then run this setup again.
    pause
    exit /b 1
)
python --version

echo.
echo [2/5] Installing Python packages...
python -m pip install --user --disable-pip-version-check -q -r requirements.txt
if errorlevel 1 (
    echo   pip failed - check your internet connection and run setup again.
    pause
    exit /b 1
)
echo   OK

echo.
echo [3/5] Checking 7-Zip...
if exist "%ProgramFiles%\7-Zip\7z.exe" (
    echo   7-Zip found.
) else if exist "%ProgramFiles(x86)%\7-Zip\7z.exe" (
    echo   7-Zip found.
) else (
    echo   Installing 7-Zip with winget...
    winget install --id 7zip.7zip -e --accept-package-agreements --accept-source-agreements
    if errorlevel 1 echo   Could not install automatically - get it from https://www.7-zip.org/
)

echo.
echo [4/5] Creating the desktop shortcut...
python "%~dp0fitgirl_autoextract.py" --install-desktop

echo.
echo [5/5] Adding "Send to > Extract and delete (FitGirl)" to the right-click menu...
python "%~dp0fitgirl_autoextract.py" --install-sendto

echo.
echo  Setup complete. Open "FitGirl Downloader" from your Desktop.
echo.
pause
