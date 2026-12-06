@echo off
setlocal
cd /d "%~dp0"

where npm >nul 2>nul
if errorlevel 1 (
  echo npm was not found. Install Node.js and ensure npm is on PATH.
  pause
  exit /b 1
)

if not defined ANDROID_KEYSTORE_PATH (
  echo Android release signing is not configured.
  echo Set ANDROID_KEYSTORE_PATH, ANDROID_KEYSTORE_PASSWORD, ANDROID_KEY_ALIAS,
  echo and ANDROID_KEY_PASSWORD before running this build.
  pause
  exit /b 1
)
if not defined ANDROID_KEYSTORE_PASSWORD (
  echo Android release signing is not configured: ANDROID_KEYSTORE_PASSWORD is missing.
  pause
  exit /b 1
)
if not defined ANDROID_KEY_ALIAS (
  echo Android release signing is not configured: ANDROID_KEY_ALIAS is missing.
  pause
  exit /b 1
)
if not defined ANDROID_KEY_PASSWORD (
  echo Android release signing is not configured: ANDROID_KEY_PASSWORD is missing.
  pause
  exit /b 1
)

echo Building the signed ARM64 Android APK only (no Windows installer)...
call npm run android:apk:release
set "buildExitCode=%errorlevel%"

if "%buildExitCode%"=="0" (
  echo.
  echo Android build completed successfully.
) else (
  echo.
  echo Android build failed with exit code %buildExitCode%.
)

pause
exit /b %buildExitCode%
