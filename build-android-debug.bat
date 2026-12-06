@echo off
setlocal
cd /d "%~dp0"

where npm >nul 2>nul
if errorlevel 1 (
  echo npm was not found. Install Node.js and ensure npm is on PATH.
  pause
  exit /b 1
)

echo Building a debug Android APK only (no Windows installer or release signing key)...
call npm run android:apk
set "buildExitCode=%errorlevel%"

if "%buildExitCode%"=="0" (
  echo.
  echo Android debug build completed successfully.
  echo The APK is available under frontend\src-tauri\gen\android\app\build\outputs\apk\.
) else (
  echo.
  echo Android debug build failed with exit code %buildExitCode%.
)

pause
exit /b %buildExitCode%
