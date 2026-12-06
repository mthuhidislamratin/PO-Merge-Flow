@echo off
setlocal
cd /d "%~dp0"

where npm >nul 2>nul
if errorlevel 1 (
  echo npm was not found. Install Node.js and ensure npm is on PATH.
  pause
  exit /b 1
)

for /f "usebackq delims=" %%V in (`npm pkg get version`) do set "APP_VERSION=%%~V"
if not defined APP_VERSION (
  echo Could not read the application version from package.json.
  pause
  exit /b 1
)

for /f "usebackq delims=" %%T in (`powershell -NoProfile -Command "Get-Date -Format 'yyyyMMdd-HHmmss-fff'"`) do set "BUILD_TIMESTAMP=%%T"
if not defined BUILD_TIMESTAMP (
  echo Could not create a unique release output folder name.
  pause
  exit /b 1
)

set "OUTPUT_DIR=%~dp0release-windows-%APP_VERSION%"
set "STAGING_DIR=%TEMP%\po-mergeflow-windows-%APP_VERSION%-%BUILD_TIMESTAMP%"

echo Using package version: %APP_VERSION%
if exist "%OUTPUT_DIR%" (
  echo Release output already exists: %OUTPUT_DIR%
  echo Move or rename the existing release folder before retrying.
  pause
  exit /b 1
)
if exist "%STAGING_DIR%" (
  echo Temporary staging folder already exists: %STAGING_DIR%
  echo Choose a new build timestamp before retrying.
  pause
  exit /b 1
)

echo Building the Windows installer only.
echo Output folder: %OUTPUT_DIR%
echo Temporary staging: %STAGING_DIR%
call npm run dist -- "--config.directories.output=%STAGING_DIR%" --publish never
set "releaseExitCode=%errorlevel%"

if "%releaseExitCode%"=="0" (
  if not exist "%STAGING_DIR%\PO-Merge-Flow-Setup-%APP_VERSION%.exe" (
    echo.
    echo The installer was not found in the staging folder.
    set "releaseExitCode=1"
  ) else (
    if not exist "%OUTPUT_DIR%" mkdir "%OUTPUT_DIR%"
    copy /y "%STAGING_DIR%\PO-Merge-Flow-Setup-%APP_VERSION%.exe" "%OUTPUT_DIR%\" >nul
    if errorlevel 1 (
      echo.
      echo Could not copy the installer to the release folder.
      set "releaseExitCode=1"
    )
    if exist "%STAGING_DIR%\PO-Merge-Flow-Setup-%APP_VERSION%.exe.blockmap" (
      copy /y "%STAGING_DIR%\PO-Merge-Flow-Setup-%APP_VERSION%.exe.blockmap" "%OUTPUT_DIR%\" >nul
      if errorlevel 1 (
        echo.
        echo Could not copy the installer blockmap to the release folder.
        set "releaseExitCode=1"
      )
    )
  )
)

if "%releaseExitCode%"=="0" (
  echo.
  echo Windows installer build completed successfully.
  echo Installer: %OUTPUT_DIR%\PO-Merge-Flow-Setup-%APP_VERSION%.exe
) else (
  echo.
  echo Windows installer build failed with exit code %releaseExitCode%.
  echo Any files created in the staging folder have been kept: %STAGING_DIR%
)

pause
exit /b %releaseExitCode%
