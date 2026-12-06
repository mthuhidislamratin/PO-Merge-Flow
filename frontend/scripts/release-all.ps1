$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
$packagePath = Join-Path $root "package.json"
$tauriConfigPath = Join-Path $root "frontend\src-tauri\tauri.conf.json"
$cargoManifestPath = Join-Path $root "frontend\src-tauri\Cargo.toml"
$androidPropertiesPath = Join-Path $root "frontend\src-tauri\gen\android\app\tauri.properties"
$readmePath = Join-Path $root "README.md"
$changelogPath = Join-Path $root "CHANGELOG.md"
$signingDirectory = Join-Path $env:LOCALAPPDATA "PO MergeFlow\signing"
$keystorePath = Join-Path $signingDirectory "release.p12"
$encryptedPasswordPath = Join-Path $signingDirectory "release-password.dpapi"
$keyAlias = "po-mergeflow-release"
Add-Type -AssemblyName System.Security

$filesToUpdate = @($packagePath, $tauriConfigPath, $cargoManifestPath, $androidPropertiesPath, $readmePath, $changelogPath)
$originalContents = @{}
foreach ($path in $filesToUpdate) {
  $originalContents[$path] = [System.IO.File]::ReadAllText($path)
}

$package = Get-Content $packagePath -Raw | ConvertFrom-Json
if ($package.version -notmatch '^(?<major>\d+)\.(?<minor>\d+)\.(?<patch>\d+)$') {
  throw "The application version must be a stable major.minor.patch value."
}
$previousVersion = $package.version
$major = [int64]$Matches["major"]
$minor = [int64]$Matches["minor"]
$patch = [int64]$Matches["patch"]
$version = "$major.$minor.$($patch + 1)"
$versionCode = ($major * 1000000) + ($minor * 1000) + $patch + 1
if ($minor -ge 1000 -or $patch -ge 1000 -or $versionCode -gt 2100000000) {
  throw "The Android version code cannot be safely incremented from $previousVersion."
}
$releaseDirectory = Join-Path $root "release-$version"
$windowsStagingDirectory = Join-Path ([System.IO.Path]::GetTempPath()) (
  "po-mergeflow-release-$version-$([guid]::NewGuid().ToString('N'))"
)
if (Test-Path $releaseDirectory) {
  throw "Release output already exists: $releaseDirectory. It will not be overwritten."
}

$gh = Get-Command gh -ErrorAction SilentlyContinue
if (-not $gh) {
  throw "GitHub CLI (gh) was not found. Install it and run 'gh auth login' to publish Windows updates."
}
& $gh.Source auth status --hostname github.com
if ($LASTEXITCODE -ne 0) {
  throw "GitHub CLI is not authenticated. Run 'gh auth login' before creating a release."
}

$keytool = Get-Command keytool -ErrorAction SilentlyContinue
if (-not $keytool) {
  throw "keytool was not found. Install a JDK before creating a signed Android release."
}

New-Item -ItemType Directory -Force -Path $signingDirectory | Out-Null
if ((Test-Path $keystorePath) -and -not (Test-Path $encryptedPasswordPath)) {
  throw "The Android keystore exists but its encrypted password file is missing. Restore the matching password file; do not generate a replacement key."
}
if ((Test-Path $encryptedPasswordPath) -and -not (Test-Path $keystorePath)) {
  throw "The encrypted Android signing password exists but its keystore is missing. Restore the matching keystore."
}

if (-not (Test-Path $keystorePath)) {
  $randomBytes = New-Object byte[] 36
  $randomNumberGenerator = New-Object System.Security.Cryptography.RNGCryptoServiceProvider
  try {
    $randomNumberGenerator.GetBytes($randomBytes)
  } finally {
    $randomNumberGenerator.Dispose()
  }
  $signingPassword = [Convert]::ToBase64String($randomBytes).TrimEnd("=").Replace("+", "-").Replace("/", "_")
  $encryptedPassword = [System.Security.Cryptography.ProtectedData]::Protect(
    [System.Text.Encoding]::UTF8.GetBytes($signingPassword),
    $null,
    [System.Security.Cryptography.DataProtectionScope]::CurrentUser
  )
  [System.IO.File]::WriteAllText($encryptedPasswordPath, [Convert]::ToBase64String($encryptedPassword))
  $env:ANDROID_KEYSTORE_PASSWORD = $signingPassword
  try {
    & $keytool.Source -genkeypair -v `
      -keystore $keystorePath `
      -storetype PKCS12 `
      -alias $keyAlias `
      -keyalg RSA `
      -keysize 3072 `
      -validity 10000 `
      -dname "CN=PO MergeFlow, O=Tauhid Ratin" `
      -storepass:env ANDROID_KEYSTORE_PASSWORD `
      -keypass:env ANDROID_KEYSTORE_PASSWORD
    if ($LASTEXITCODE -ne 0) {
      Remove-Item $encryptedPasswordPath -Force -ErrorAction SilentlyContinue
      throw "Could not create the Android release signing key."
    }
  } finally {
    Remove-Item Env:ANDROID_KEYSTORE_PASSWORD -ErrorAction SilentlyContinue
  }
} else {
  $encryptedPassword = [Convert]::FromBase64String([System.IO.File]::ReadAllText($encryptedPasswordPath))
  $passwordBytes = [System.Security.Cryptography.ProtectedData]::Unprotect(
    $encryptedPassword,
    $null,
    [System.Security.Cryptography.DataProtectionScope]::CurrentUser
  )
  $signingPassword = [System.Text.Encoding]::UTF8.GetString($passwordBytes)
}

$env:ANDROID_KEYSTORE_PATH = $keystorePath
$env:ANDROID_KEYSTORE_PASSWORD = $signingPassword
$env:ANDROID_KEY_ALIAS = $keyAlias
$env:ANDROID_KEY_PASSWORD = $signingPassword

$releaseStarted = $false
$githubReleaseCreated = $false
$githubReleasePublished = $false
$locationPushed = $false
try {
  $packageText = $originalContents[$packagePath]
  $tauriConfigText = $originalContents[$tauriConfigPath]
  $cargoText = $originalContents[$cargoManifestPath]
  $androidPropertiesText = $originalContents[$androidPropertiesPath]
  $readmeText = $originalContents[$readmePath]
  $changelogText = $originalContents[$changelogPath]

  $packageText = [regex]::new('"version":\s*"' + [regex]::Escape($previousVersion) + '"').Replace($packageText, '"version": "' + $version + '"', 1)
  $tauriConfigText = [regex]::new('"version":\s*"' + [regex]::Escape($previousVersion) + '"').Replace($tauriConfigText, '"version": "' + $version + '"', 1)
  $cargoText = [regex]::new('(?m)^version = "' + [regex]::Escape($previousVersion) + '"$').Replace($cargoText, 'version = "' + $version + '"', 1)
  $androidPropertiesText = [regex]::new('(?m)^tauri\.android\.versionName=.*$').Replace($androidPropertiesText, "tauri.android.versionName=$version", 1)
  $androidPropertiesText = [regex]::new('(?m)^tauri\.android\.versionCode=.*$').Replace($androidPropertiesText, "tauri.android.versionCode=$versionCode", 1)
  if ($packageText -eq $originalContents[$packagePath] -or
      $tauriConfigText -eq $originalContents[$tauriConfigPath] -or
      $cargoText -eq $originalContents[$cargoManifestPath]) {
    throw "Could not synchronize the version across the Windows and Android app manifests."
  }

  $readmeText = $readmeText.Replace("**Current desktop release: $previousVersion**", "**Current release: $version**")
  $readmeText = $readmeText.Replace("**Current release: $previousVersion**", "**Current release: $version**")
  $readmeText = $readmeText.Replace("release-$previousVersion\PO-Merge-Flow-Setup-$previousVersion.exe", "release-$version\PO-Merge-Flow-Setup-$version.exe")
  $releaseNotes = @"
## $version

- Refreshed the purchase-order workspace with bundled Sofia Sans typography and a soft, modern visual style.
- Improved empty states and clarified the upload, review, and export workflow.
- Kept report downloads unavailable until a batch is ready.

"@
  if ($changelogText -notmatch ('(?m)^## ' + [regex]::Escape($version) + '$')) {
    $changelogText = $releaseNotes + $changelogText
  }

  [System.IO.File]::WriteAllText($packagePath, $packageText, [System.Text.UTF8Encoding]::new($false))
  [System.IO.File]::WriteAllText($tauriConfigPath, $tauriConfigText, [System.Text.UTF8Encoding]::new($false))
  [System.IO.File]::WriteAllText($cargoManifestPath, $cargoText, [System.Text.UTF8Encoding]::new($false))
  [System.IO.File]::WriteAllText($androidPropertiesPath, $androidPropertiesText, [System.Text.UTF8Encoding]::new($false))
  [System.IO.File]::WriteAllText($readmePath, $readmeText, [System.Text.UTF8Encoding]::new($false))
  [System.IO.File]::WriteAllText($changelogPath, $changelogText, [System.Text.UTF8Encoding]::new($false))

  Push-Location $root
  $locationPushed = $true
  $releaseStarted = $true
  Write-Host "Building PO MergeFlow release $version..."
  & npm run dist -- "--config.directories.output=$windowsStagingDirectory"
  if ($LASTEXITCODE -ne 0) {
    throw "Windows release build failed with exit code $LASTEXITCODE."
  }
  $stagedWindowsInstaller = Join-Path $windowsStagingDirectory "PO-Merge-Flow-Setup-$version.exe"
  if (-not (Test-Path $stagedWindowsInstaller)) {
    throw "The Windows installer was not created: $stagedWindowsInstaller"
  }
  New-Item -ItemType Directory -Force -Path $releaseDirectory | Out-Null
  $windowsInstaller = Join-Path $releaseDirectory "PO-Merge-Flow-Setup-$version.exe"
  Copy-Item -LiteralPath $stagedWindowsInstaller -Destination $windowsInstaller
  $stagedBlockmap = "$stagedWindowsInstaller.blockmap"
  if (Test-Path $stagedBlockmap) {
    Copy-Item -LiteralPath $stagedBlockmap -Destination "$windowsInstaller.blockmap"
  }

  & npm run android:apk:release
  if ($LASTEXITCODE -ne 0) {
    throw "Android release APK build failed with exit code $LASTEXITCODE."
  }

  $androidOutput = Join-Path $root "frontend\src-tauri\gen\android\app\build\outputs\apk"
  $androidApk = Get-ChildItem $androidOutput -Filter "*.apk" -File -Recurse |
    Where-Object { $_.FullName -match '\\release\\' -and $_.Name -notmatch 'androidTest' } |
    Sort-Object LastWriteTime -Descending |
    Select-Object -First 1
  if (-not $androidApk) {
    throw "Could not find the signed Android release APK under $androidOutput."
  }
  if ($androidApk.Length -gt 60MB) {
    throw "The optimized Android APK is $([math]::Round($androidApk.Length / 1MB, 1)) MB, exceeding the 60 MB release size limit."
  }

  $androidInstaller = Join-Path $releaseDirectory "PO-Merge-Flow-Android-$version.apk"
  Copy-Item $androidApk.FullName $androidInstaller

  $sdkPath = if ($env:ANDROID_HOME) { $env:ANDROID_HOME } else { Join-Path $env:LOCALAPPDATA "Android\Sdk" }
  $apksigner = Get-ChildItem (Join-Path $sdkPath "build-tools") -Filter "apksigner.bat" -File -Recurse |
    Sort-Object FullName -Descending |
    Select-Object -First 1
  if (-not $apksigner) {
    throw "apksigner was not found under the Android SDK build-tools directory."
  }
  & $apksigner.FullName verify $androidInstaller
  if ($LASTEXITCODE -ne 0) {
    throw "Android APK signature verification failed."
  }

  $windowsInstallerName = [System.IO.Path]::GetFileName($windowsInstaller)
  $windowsInstallerInfo = Get-Item -LiteralPath $windowsInstaller
  $windowsInstallerStream = [System.IO.File]::OpenRead($windowsInstaller)
  $sha512 = [System.Security.Cryptography.SHA512]::Create()
  try {
    $windowsInstallerHash = [Convert]::ToBase64String($sha512.ComputeHash($windowsInstallerStream))
  } finally {
    $windowsInstallerStream.Dispose()
    $sha512.Dispose()
  }
  $updateManifest = Join-Path $releaseDirectory "latest.yml"
  $releaseDate = [DateTime]::UtcNow.ToString("yyyy-MM-ddTHH:mm:ss.fffZ")
  $updateManifestText = @"
version: "$version"
files:
  - url: "$windowsInstallerName"
    sha512: "$windowsInstallerHash"
    size: $($windowsInstallerInfo.Length)
path: "$windowsInstallerName"
sha512: "$windowsInstallerHash"
releaseDate: "$releaseDate"
"@
  [System.IO.File]::WriteAllText($updateManifest, $updateManifestText, [System.Text.UTF8Encoding]::new($false))

  $releaseTag = "v$version"
  $releaseAssets = @($windowsInstaller, $androidInstaller, $updateManifest)
  $windowsBlockmap = "$windowsInstaller.blockmap"
  if (Test-Path $windowsBlockmap) {
    $releaseAssets += $windowsBlockmap
  }
  & $gh.Source release create $releaseTag @releaseAssets `
    --draft `
    --title "PO Merge Flow $version" `
    --generate-notes `
    --repo "mthuhidislamratin/PO-Merge-Flow"
  if ($LASTEXITCODE -ne 0) {
    throw "Could not create the draft GitHub release $releaseTag."
  }
  $githubReleaseCreated = $true

  & $gh.Source release edit $releaseTag --draft=false --latest --repo "mthuhidislamratin/PO-Merge-Flow"
  if ($LASTEXITCODE -ne 0) {
    throw "Could not publish the GitHub release $releaseTag."
  }
  $githubReleasePublished = $true

  Write-Host ""
  Write-Host "Release $version is ready:"
  Write-Host "  Windows: $windowsInstaller"
  Write-Host "  Android: $androidInstaller ($([math]::Round((Get-Item $androidInstaller).Length / 1MB, 1)) MB)"
  Write-Host "  Update manifest: $updateManifest"
  Write-Host "  GitHub release: https://github.com/mthuhidislamratin/PO-Merge-Flow/releases/tag/$releaseTag"
  Write-Host "The Android signing key is stored outside the repository at $signingDirectory. Back up this key and its encrypted password file together."
} catch {
  foreach ($path in $filesToUpdate) {
    [System.IO.File]::WriteAllText($path, $originalContents[$path], [System.Text.UTF8Encoding]::new($false))
  }
  throw
} finally {
  if ($locationPushed) {
    Pop-Location
  }
  Remove-Item Env:ANDROID_KEYSTORE_PATH -ErrorAction SilentlyContinue
  Remove-Item Env:ANDROID_KEYSTORE_PASSWORD -ErrorAction SilentlyContinue
  Remove-Item Env:ANDROID_KEY_ALIAS -ErrorAction SilentlyContinue
  Remove-Item Env:ANDROID_KEY_PASSWORD -ErrorAction SilentlyContinue
  Remove-Variable signingPassword, passwordBytes, encryptedPassword -ErrorAction SilentlyContinue
  if ($githubReleaseCreated -and -not $githubReleasePublished) {
    & $gh.Source release delete "v$version" --yes --cleanup-tag --repo "mthuhidislamratin/PO-Merge-Flow" 2>$null
  }
  if (Test-Path $windowsStagingDirectory) {
    Remove-Item -LiteralPath $windowsStagingDirectory -Recurse -Force
  }
}
