$ErrorActionPreference = 'Stop'
# Native device host for the staging acceptance (no WebView, no VM). It pairs with the staging
# backend using a short-lived token and serves the local tools the permission chain needs.
$stage = Join-Path $env:TEMP 'canalla-127-stage'
$py = 'C:\Users\Volkr\Documents\Codex\2026-09-13\x20\outputs\worktrees\alex-llm\ozone-daisy\alex-llm\apps\backend\.venv\Scripts\python.exe'
$login = & $py -c "import httpx;r=httpx.post('http://127.0.0.1:8000/auth/login',json={'email':'staging-owner-127@example.com','password':'stage-password-127'});print(r.json()['access_token'])"
$env:ALEX_BACKEND_URL = 'http://127.0.0.1:8000'
$env:ALEX_TOKEN = $login.Trim()
$env:ALEX_DEVICE_NAME = 'E2E native host'
$env:ALEX_WORKSPACE_ROOTS = (Join-Path $stage 'workspace')
$env:ALEX_LLM_DATA_DIR = (Join-Path $stage 'root')
$env:ALEX_DEVICE_DIR = (Join-Path $stage 'device')
$env:ALEX_DEVICE_CREDENTIAL_TARGET = 'Canalla LLM/staging/127'
$hostLoop = Join-Path $stage 'alex-host-loop.exe'
$process = Start-Process -FilePath $hostLoop -WorkingDirectory $stage -WindowStyle Hidden -PassThru `
  -RedirectStandardOutput (Join-Path $stage 'logs\e2e-host.out.log') `
  -RedirectStandardError (Join-Path $stage 'logs\e2e-host.err.log')
"host_loop_pid=$($process.Id)"
