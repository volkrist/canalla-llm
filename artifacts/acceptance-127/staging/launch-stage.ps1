param([switch]$Stop, [switch]$Live)

# Isolated staging runtime for Canalla 1.2.7. Every mutable path lives under %TEMP%; the
# production data root, credentials, pairing and the installed 1.2.6 product are never used.
#
# `-Live` points the same window at the real model on the US-MO-1 volume instead of the staging
# server: direct provider mode, the RunPod controller, and the MO-1 placement added to the
# product's own allocator. One Pod at a time, the user's own money policy, background monitor on
# so the startup deadline and the idle stop are live.
$stage = Join-Path $env:TEMP 'canalla-127-stage'
$repo = Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $PSScriptRoot))
$exe = Join-Path $stage 'alex-llm.exe'
$fake = Join-Path $stage 'fake'
$logs = Join-Path $stage 'logs'

function Stop-Stage {
  Get-Process -Name 'alex-llm' -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.Id -Force }
  Get-Process -Name 'alex-backend' -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.Id -Force }
  Get-Process -Name 'alex-host-loop' -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.Id -Force }
  # The dev-owned backend runs as `python -m app.runtime_entry`, so a name filter for the packaged
  # binary never matches it. A leftover one keeps port 8000 and the next window adopts it as an
  # external backend — which is exactly how a `-Live` relaunch once kept talking to the static
  # staging model. The command line is the only stable identifier; production is packaged, never
  # python.
  Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -match 'app\.runtime_entry' } |
    ForEach-Object { try { Stop-Process -Id $_.ProcessId -Force } catch { } }
}

if ($Stop) {
  Stop-Stage
  Get-Process -Name 'python' -ErrorAction SilentlyContinue |
    Where-Object { $_.Path -like '*canalla-127-stage*' } |
    ForEach-Object { Stop-Process -Id $_.Id -Force }
  Write-Output 'stage=stopped'
  exit 0
}

New-Item -ItemType Directory -Force -Path $fake, $logs | Out-Null
Stop-Stage

$env:ALEX_LLM_DATA_DIR = Join-Path $stage 'root'
$env:ALEX_DEVICE_DIR = Join-Path $stage 'device'
$env:ALEX_DEVICE_CREDENTIAL_TARGET = 'Canalla LLM/staging/127'
$env:ALEX_RUNTIME_MODE = 'dev_owned'
$env:ALEX_AI_MODE = 'direct'
$env:ALEX_BACKEND_PYTHON = (Resolve-Path (Join-Path $repo 'apps\backend\.venv\Scripts\python.exe')).Path
# The verifier's `command` check runs a real interpreter outside the packaged sidecar; without
# this the controller honestly omits it instead of faking a pass.
$env:ALEX_PYTHON = $env:ALEX_BACKEND_PYTHON
$env:LLM_PROVIDER = 'llamacpp'
$env:ALEX_WORKSPACE_ROOTS = (Join-Path $stage 'workspace')
$env:WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS = '--remote-debugging-port=9243'
$env:TINYFISH_API_KEY = ''
$env:ADMIN_EMAILS = '[]'
$env:APP_ENV = 'development'
# The real frontend runs from https://tauri.localhost; the packaged launch sets this itself, and
# a dev-owned staging launch has to state it or the window cannot reach its own backend.
$env:CORS_ORIGINS = '["https://tauri.localhost","tauri://localhost"]'
# A test can pin a small window on purpose: compaction must trigger and the task must continue.
if ($env:ALEX_STAGE_CONTEXT_WINDOW) {
  $env:LLM_CONTEXT_WINDOW = $env:ALEX_STAGE_CONTEXT_WINDOW
}

if ($Live) {
  Remove-Item Env:LLM_BASE_URL -ErrorAction SilentlyContinue
  # The paid acceptance is only valid for the binary it actually ran. Record which one the stage
  # launched, so a rollout can refuse a LIVE result that belongs to another build.
  $liveHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $exe).Hash.ToLowerInvariant()
  [ordered]@{ exe_sha256 = $liveHash; at = (Get-Date).ToString('o'); mode = 'live' } |
    ConvertTo-Json | Set-Content -LiteralPath (Join-Path $stage 'live-binary.json') -Encoding UTF8
  Write-Output ('live_binary_sha256=' + $liveHash)
  $env:LLM_CONNECTION_MODE = 'runpod'
  $env:LLM_MODEL = 'orcarouter-qwen38-27b-q5km'
  # The Pod's own gateway key the product generates per installation. Staging only, never a real
  # secret: it authenticates the client to the Pod that this same backend creates.
  $env:LLM_API_KEY = 'staging-live-gateway-key-0123456789abcdef0123456789abcdef'
  $env:RUNPOD_DATACENTERS = 'US-MO-1:y92bt25ru8'
  # The provisioning + model-load path in MO-1 has taken longer than the product default of 300 s,
  # and D-9 then stops the Pod honestly with `startup_timeout`. 900 s is still a hard deadline and
  # the user's own session budget still bounds the money; it is an operator-side bound, not a
  # client one.
  $env:COMPUTE_STARTUP_TIMEOUT_SECONDS = '900'
  $env:COMPUTE_BACKGROUND_ENABLED = 'true'
  $env:ALLOW_USER_COMPUTE_START = 'true'
} else {
  $env:LLM_CONNECTION_MODE = 'static'
  $env:LLM_BASE_URL = 'http://127.0.0.1:18081'
  $env:LLM_MODEL = 'fake-qwen'
  $env:COMPUTE_BACKGROUND_ENABLED = 'false'
  $env:ALLOW_USER_COMPUTE_START = 'false'
}

Start-Process -FilePath (Join-Path $stage 'alex-llm.exe') -WorkingDirectory $stage | Out-Null
Write-Output ('launched mode=' + $(if ($Live) { 'live' } else { 'static-staging' }))
