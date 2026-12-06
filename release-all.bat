@echo off
setlocal
cd /d "%~dp0"

where npm >nul 2>nul
if errorlevel 1 (
  echo npm was not found. Install Node.js and ensure npm is on PATH.
  pause
  exit /b 1
)

echo Starting the combined release: Windows installer and signed Android APK by tauhid-ratin...
call npm run release:all
set "releaseExitCode=%errorlevel%"

if "%releaseExitCode%"=="0" (
  echo.
  echo Release completed successfully.
) else (
  echo.
  echo Release failed with exit code %releaseExitCode%.
)

pause
exit /b %releaseExitCode%
