param(
  # A test build never touches the production updater signing key and is never published. It is
  # otherwise identical to a release build, so what it produces is a real installer to install and
  # upgrade with.
  [switch]$TestBuild
)
$ErrorActionPreference = 'Stop'
$cargoBin = Join-Path $env:USERPROFILE '.cargo\bin'
if (Test-Path $cargoBin) { $env:PATH = "$cargoBin;$env:PATH" }
$repo = Split-Path -Parent $PSScriptRoot
& (Join-Path $PSScriptRoot 'build-backend-sidecar.ps1')
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
# The Tor daemon the product ships. It is fetched, verified against the pin in
# scripts/tor-runtime.json and staged into the bundle resources; a hash that does not match stops
# the build here instead of shipping an unexpected runtime.
$python = Join-Path $repo 'apps\backend\.venv\Scripts\python.exe'
if (-not (Test-Path $python)) { throw "PYTHON_MISSING: $python" }
# A cache directory the pipeline restores from makes a later build independent of the Tor Project's
# host; the script still verifies every byte against scripts/tor-runtime.json before staging, so a
# cache hit is never trusted blindly.
$torArgs = @((Join-Path $PSScriptRoot 'fetch-tor-runtime.py'))
if ($env:TOR_RUNTIME_CACHE) { $torArgs += @('--cache', $env:TOR_RUNTIME_CACHE) }
& $python @torArgs
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
# Updater signing: the private key never lives in the repository. Point
# TAURI_SIGNING_PRIVATE_KEY(_PATH) at it, or keep it at the operator's own path below.
#
# Tauri's bundler prompts for a password when the password variable is missing, and a prompt hangs an
# automated build (on Windows it reads the console directly, so redirecting stdin does not help).
# The split is therefore explicit: with a password-protected key the bundler signs the artifact
# itself, and without one the bundler step is skipped and the installer is signed right here. The
# updater accepts the installer as its artifact, so the signature is the same either way.
#
# `-TestBuild` skips this whole block: no key is read and no signature is produced.
$bundlerSigns = $false
if (-not $TestBuild) {
  # A release build never guesses a key. The production-looking path is the only default, and the
  # password is read from the Credential Manager by production-signing.ps1 (never from an env var
  # that a caller might have forgotten). The previous version silently fell back to the test key;
  # that produced a valid .sig from the wrong identity and a release gate failure.
  if (-not $env:TAURI_SIGNING_PRIVATE_KEY -and -not $env:TAURI_SIGNING_PRIVATE_KEY_PATH) {
    $production = Join-Path $env:USERPROFILE '.canalla-updater\production\canalla-updater-production.key'
    if (Test-Path $production) { $env:TAURI_SIGNING_PRIVATE_KEY_PATH = $production }
  }
  if (-not $env:TAURI_SIGNING_PRIVATE_KEY -and -not $env:TAURI_SIGNING_PRIVATE_KEY_PATH) {
    throw 'UPDATER_SIGNING_KEY_MISSING: production key not found and no key was supplied; refusing to build a release artifact'
  }
  if ($env:TAURI_SIGNING_PRIVATE_KEY_PATH) {
    $resolved = Resolve-Path $env:TAURI_SIGNING_PRIVATE_KEY_PATH -ErrorAction SilentlyContinue
    if (-not $resolved) { throw ('UPDATER_SIGNING_KEY_MISSING: ' + $env:TAURI_SIGNING_PRIVATE_KEY_PATH) }
    $env:TAURI_SIGNING_PRIVATE_KEY_PATH = $resolved.Path
  }
  # The password stays in the Credential Manager. The bundler is not allowed to sign, because it
  # would either prompt (and hang) or read an empty password; the installer is signed explicitly
  # through production-signing.ps1 after the bundle step.
  $bundlerSigns = $false
}
$srcTauri = Join-Path $repo 'apps\desktop\src-tauri'
Push-Location $srcTauri
try {
  # cargo writes compiler progress to stderr; `$ErrorActionPreference = 'Stop'` turns that into a
  # terminating NativeCommandError and the release build stopped before producing anything. The
  # exit code is the only failure signal that matters here, so it is captured explicitly.
  $previousPreference = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  cargo build --release --bin alex-host-loop 2>&1 | ForEach-Object { "$_" }
  $cargoCode = $LASTEXITCODE
  $ErrorActionPreference = $previousPreference
  if ($cargoCode -ne 0) { exit $cargoCode }
} finally { Pop-Location }
& (Join-Path $PSScriptRoot 'stage-native-runtime.ps1')
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
# The compiled enrollment default. ``gateway.rs`` reads it with ``option_env!``, so it is baked at
# compile time and may be overridden at runtime — but a release build must never omit it: the
# 1.2.0 installer shipped without it and every fresh install showed an empty «Адрес Gateway» with
# a disabled «Подключить». An explicit value wins, so a test build can still point elsewhere.
if (-not $env:ALEX_GATEWAY_URL) { $env:ALEX_GATEWAY_URL = 'https://gateway.12testers.store' }
Write-Host ('ALEX_GATEWAY_URL=' + $env:ALEX_GATEWAY_URL)
Push-Location (Join-Path $repo 'apps\desktop')
try {
  if ($bundlerSigns) {
    npm run tauri build 2>&1 | ForEach-Object { "$_" }
  } else {
    $override = Join-Path $env:TEMP 'canalla-build-without-updater-signing.json'
    '{"bundle":{"createUpdaterArtifacts":false}}' | Set-Content -Encoding ascii $override
    $previousPreference = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    npm run tauri build -- --config $override 2>&1 | ForEach-Object { "$_" }
    $buildCode = $LASTEXITCODE
    $ErrorActionPreference = $previousPreference
    if ($buildCode -ne 0) { exit $buildCode }
    if (-not $TestBuild) {
      $built = Get-ChildItem (Join-Path $srcTauri 'target\release\bundle\nsis') -Filter '*setup.exe' -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1
      if (-not $built) { throw 'INSTALLER_MISSING: the bundle step produced no setup.exe' }
      # The production signing script owns the Credential Manager password. Calling it here keeps
      # the secret out of this process, out of the environment and out of the command line.
      $sign = Join-Path $PSScriptRoot 'production-signing.ps1'
      if (-not $env:TAURI_SIGNING_PRIVATE_KEY_PATH) {
        throw 'UPDATER_SIGNING_KEY_MISSING: TAURI_SIGNING_PRIVATE_KEY_PATH is empty'
      }
      & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $sign -Action Sign -KeyPath $env:TAURI_SIGNING_PRIVATE_KEY_PATH -File $built.FullName
      if ($LASTEXITCODE -ne 0) { throw 'UPDATER_SIGNING_FAILED: the installer was not signed with the production identity' }
      $sig = "$($built.FullName).sig"
      if (-not (Test-Path $sig)) { throw 'UPDATER_SIGNING_FAILED: no .sig next to the installer' }
      Write-Host ('SIGNED ' + $built.FullName + ' -> ' + $sig)
      # Fail closed: a test-key signature must never leave a release build as if it were releasable.
      $gate = Join-Path $PSScriptRoot 'release-gate.py'
      $python = Join-Path $repo 'apps\backend\.venv\Scripts\python.exe'
      & $python $gate verify-artifact --installer $built.FullName
      if ($LASTEXITCODE -ne 0) { throw 'ARTIFACT_GATE_FAILED: the signed installer did not verify against the production public key' }
    }
    if ($TestBuild) { Write-Host 'TEST BUILD: no updater signing key was read and no signature was produced' }
  }
  if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
} finally { Pop-Location }
$nsis = Get-ChildItem -Recurse (Join-Path $repo 'apps\desktop\src-tauri\target\release\bundle\nsis') -Filter '*setup.exe' -ErrorAction SilentlyContinue |
  Sort-Object LastWriteTime -Descending |
  Select-Object -First 1
$desktop = @(
  (Join-Path $repo 'apps\desktop\src-tauri\target\release\alex-llm.exe'),
  (Join-Path $repo 'apps\desktop\src-tauri\target\release\Canalla LLM.exe'),
  (Join-Path $repo 'apps\desktop\src-tauri\target\release\Alex LLM.exe')
) | Where-Object { Test-Path $_ } | Select-Object -First 1
# The guard for exactly the 1.2.0 defect: the built executable must carry the production Gateway
# URL as a standalone literal, or the build stops here instead of shipping a client that cannot
# enroll without a human typing the address.
if (-not $desktop) { throw 'PACKAGED_EXE_MISSING: no built desktop executable to verify' }
& $python (Join-Path $PSScriptRoot 'verify-packaged-gateway-url.py') $desktop
if ($LASTEXITCODE -ne 0) { throw 'GATEWAY_URL_NOT_BAKED: the client would not know its Gateway' }
$sidecar = Join-Path $repo 'apps\desktop\src-tauri\sidecar\alex-backend\alex-backend.exe'
$sum = Join-Path $repo 'apps\desktop\src-tauri\sidecar\SHA256SUMS.txt'
function Write-Hash($path) {
  if (-not (Test-Path $path)) { return }
  $hash = (Get-FileHash $path -Algorithm SHA256).Hash.ToLowerInvariant()
  $size = (Get-Item $path).Length
  Add-Content -Encoding ascii $sum ("{0}  {1}  sha256:{2}" -f (Split-Path $path -Leaf), $size, $hash)
  Write-Host ("{0} SIZE {1} SHA256 {2}" -f $path, $size, $hash)
}
Write-Hash $desktop
if ($nsis) { Write-Hash $nsis.FullName }
Write-Hash $sidecar
$torBinary = Join-Path $srcTauri 'runtime\tor\tor.exe'
if (Test-Path $torBinary) { Write-Hash $torBinary }
