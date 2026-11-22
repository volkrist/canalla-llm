param([switch]$Stop)

# Isolated staging runtime for Canalla 1.2.7. Every mutable path lives under %TEMP%; the
# production data root, credentials, pairing and the installed 1.2.6 product are never used.
$stage = Join-Path $env:TEMP 'canalla-127-stage'
$exe = Join-Path $stage 'alex-llm.exe'
$fake = Join-Path $stage 'fake'
$logs = Join-Path $stage 'logs'

function Stop-Stage {
  Get-Process -Name 'alex-llm' -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.Id -Force }
  Get-Process -Name 'alex-backend' -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.Id -Force }
  Get-Process -Name 'alex-host-loop' -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.Id -Force }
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
$env:ALEX_BACKEND_PYTHON = (Resolve-Path 'apps\backend\.venv\Scripts\python.exe').Path
$env:LLM_PROVIDER = 'llamacpp'
$env:LLM_CONNECTION_MODE = 'static'
$env:LLM_BASE_URL = 'http://127.0.0.1:18081'
$env:LLM_MODEL = 'fake-qwen'
$env:ALEX_WORKSPACE_ROOTS = (Join-Path $stage 'workspace')
$env:WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS = '--remote-debugging-port=9243'
$env:COMPUTE_BACKGROUND_ENABLED = 'false'
$env:ALLOW_USER_COMPUTE_START = 'false'
$env:TINYFISH_API_KEY = ''
$env:ADMIN_EMAILS = '[]'
$env:APP_ENV = 'development'
# The real frontend runs from https://tauri.localhost; the packaged launch sets this itself, and
# a dev-owned staging launch has to state it or the window cannot reach its own backend.
$env:CORS_ORIGINS = '["https://tauri.localhost","tauri://localhost"]'

Start-Process -FilePath (Join-Path $stage 'alex-llm.exe') -WorkingDirectory $stage | Out-Null
Write-Output 'launched'
