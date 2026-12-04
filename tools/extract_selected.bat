@echo off
title FitGirl Extract Selected
:: Double-click: opens a file picker. Or drag archives onto this file.
:: Selected archive sets are extracted one by one, then PERMANENTLY deleted.
:: Add --keep-archives after --pause to keep them instead.
python "%~dp0fitgirl_autoextract.py" --pause --files %*
