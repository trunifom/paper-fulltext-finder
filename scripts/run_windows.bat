@echo off
setlocal
chcp 65001 >nul
set PYTHONUTF8=1

echo [fulltext-retriever] Starte Windows-Starter...
cd /d "%~dp0.."

if not exist ".venv\Scripts\activate.bat" (
    echo [ERROR] .venv nicht gefunden. Bitte zuerst Virtualenv erstellen.
    pause
    exit /b 1
)

call ".venv\Scripts\activate.bat"
fulltext-retriever %*
set "RC=%ERRORLEVEL%"

echo.
echo [fulltext-retriever] Beendet mit Exit-Code %RC%.
pause
exit /b %RC%
