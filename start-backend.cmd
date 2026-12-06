@echo off
setlocal

cd /d "%~dp0backend"

if exist ".venv\Scripts\python.exe" (
  set "PYTHON=.venv\Scripts\python.exe"
) else (
  set "PYTHON=python"
)

echo Starting PO MergeFlow API on http://127.0.0.1:5174
%PYTHON% -m uvicorn app.main:app --host 127.0.0.1 --port 5174

if errorlevel 1 (
  echo.
  echo The API could not be started. Install dependencies with:
  echo   python -m pip install -r requirements.txt
  pause
)

endlocal