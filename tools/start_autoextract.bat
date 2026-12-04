@echo off
title FitGirl Auto-Extract
:: Folder FDM downloads into. Change this if you use a different folder.
set "WATCH=%USERPROFILE%\Downloads"

:: Archives are PERMANENTLY deleted after a successful extract.
:: Add --keep-archives below to keep them instead.
python "%~dp0fitgirl_autoextract.py" --watch "%WATCH%"
pause
