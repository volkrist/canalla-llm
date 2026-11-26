param([switch]$Stop)

# Free reproduction runtime: the same window as `-Live`, but inference is the deterministic staging
# server and the compute session is seeded, so no Pod is created and nothing is billed.
$stage = Join-Path $env:TEMP 'canalla-127-stage'
$exe = Join-Path $stage 'alex-llm.exe'
$logs = Join-Path $stage 'logs'

function Stop-Stage {
  Get-Process -Name 'alex-llm' -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.Id -Force }
  Get-Process -Name 'alex-backend' -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.Id -Force }
  # In dev-owned mode the backend is the venv python, not `alex-backend.exe`; leaving it behind keeps
  # port 8000 busy and makes the next supervisor spawn look like a boot failure.
  Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.CommandLine -like '*canalla-127-stage*' -or $_.CommandLine -like '*runtime_entry*' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}

if ($Stop) { Stop-Stage; Write-Output 'stage=stopped'; exit 0 }

New-Item -ItemType Directory -Force -Path $logs | Out-Null
Stop-Stage

$env:ALEX_LLM_DATA_DIR = Join-Path $stage 'root'
$env:ALEX_DEVICE_DIR = Join-Path $stage 'device'
$env:ALEX_DEVICE_CREDENTIAL_TARGET = 'Canalla LLM/staging/127'
$env:ALEX_RUNTIME_MODE = 'dev_owned'
$env:ALEX_AI_MODE = 'direct'
$env:ALEX_BACKEND_PYTHON = (Resolve-Path 'apps\backend\.venv\Scripts\python.exe').Path
$env:LLM_PROVIDER = 'llamacpp'
$env:ALEX_WORKSPACE_ROOTS = (Join-Path $stage 'workspace')
$env:WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS = '--remote-debugging-port=9243'
$env:TINYFISH_API_KEY = ''
$env:ADMIN_EMAILS = '[]'
$env:APP_ENV = 'development'
$env:CORS_ORIGINS = '["https://tauri.localhost","tauri://localhost"]'

# The point of the reproduction: the backend believes a real compute session is live, while the
# model itself is the free staging server.
$env:LLM_CONNECTION_MODE = 'static'
$env:LLM_BASE_URL = 'http://127.0.0.1:18081'
$env:LLM_MODEL = 'fake-qwen'
$env:COMPUTE_BACKGROUND_ENABLED = 'true'
$env:ALLOW_USER_COMPUTE_START = 'true'

Start-Process -FilePath $exe -WorkingDirectory $stage | Out-Null
Write-Output 'launched mode=repro'
