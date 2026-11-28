$ErrorActionPreference = 'Continue'
# Host-side acceptance for the clean-VM force-kill/relaunch step.
#
# It uses the SAME packaged artefacts as the installer (release alex-llm.exe + the staged sidecar)
# in a data root under %TEMP%, and it reproduces the VM's starting point exactly: a database at
# revision 0017, so the first launch performs a real pre-upgrade backup and the 0017 -> 0018
# migration before the desktop is force-killed.
#
# Invariants checked:
#   * the owned sidecar dies with the force-killed desktop (kill-on-close Job Object)
#   * the port is free again, nothing is left listening
#   * the next launch reaches /health on a fresh supervisor and a fresh backend
#   * a third launch works and nothing is left behind at the end
$repo = 'C:\Users\Volkr\Documents\Codex\2026-09-13\x20\outputs\worktrees\alex-llm\ozone-daisy\alex-llm'
$stage = Join-Path $env:TEMP 'canalla-host-relaunch'
$root = Join-Path $stage 'root'
$device = Join-Path $stage 'device'
$app = Join-Path $stage 'app'
$python = Join-Path $repo 'apps\backend\.venv\Scripts\python.exe'
$failures = New-Object System.Collections.Generic.List[string]

if (Test-Path $stage) { Remove-Item -Recurse -Force $stage }
New-Item -ItemType Directory -Force -Path $app, $device, (Join-Path $root 'data') | Out-Null

Copy-Item (Join-Path $repo 'apps\desktop\src-tauri\target\release\alex-llm.exe') (Join-Path $app 'alex-llm.exe')
Copy-Item (Join-Path $repo 'apps\desktop\src-tauri\target\release\alex-host-loop.exe') (Join-Path $app 'alex-host-loop.exe')
$sidecarSrc = Join-Path $repo 'apps\desktop\src-tauri\sidecar\alex-backend'
$sidecarDst = Join-Path $app 'sidecar\alex-backend'
New-Item -ItemType Directory -Force -Path $sidecarDst | Out-Null
robocopy $sidecarSrc $sidecarDst /E /NFL /NDL /NJH /NJS /NP | Out-Null
Write-Output ("STAGE_EXE_SHA256 " + (Get-FileHash (Join-Path $app 'alex-llm.exe') -Algorithm SHA256).Hash.ToLower())
Write-Output ("STAGE_SIDECAR_SHA256 " + (Get-FileHash (Join-Path $sidecarDst 'alex-backend.exe') -Algorithm SHA256).Hash.ToLower())

# A database at 0017, like the one the clean VM carried into the relaunch run.
Push-Location (Join-Path $repo 'apps\backend')
try {
  $env:DATABASE_URL = 'sqlite:///' + (($root -replace '\\', '/') + '/data/alex.db')
  $env:JWT_SECRET = 'relaunch-acceptance-secret-0123456789abcdef'
  & $python -m alembic upgrade 0017 2>&1 | Select-Object -Last 3 | ForEach-Object { Write-Output ("ALEMBIC_SETUP " + $_) }
} finally {
  Remove-Item Env:DATABASE_URL -ErrorAction SilentlyContinue
  Remove-Item Env:JWT_SECRET -ErrorAction SilentlyContinue
  Pop-Location
}
$db = Join-Path $root 'data\alex.db'
Write-Output ("DB_AT_START exists=" + (Test-Path $db) + " bytes=" + $(if (Test-Path $db) { (Get-Item $db).Length } else { 0 }))

$env:ALEX_LLM_DATA_DIR = $root
$env:ALEX_DEVICE_DIR = $device
$env:ALEX_DEVICE_CREDENTIAL_TARGET = 'Canalla LLM/relaunch-diag'
$env:ALEX_RUNTIME_MODE = 'packaged'
$env:ALEX_AI_MODE = 'direct'
$env:APP_ENV = 'development'
$env:LLM_CONNECTION_MODE = 'static'
$env:LLM_BASE_URL = 'http://127.0.0.1:18081'
$env:LLM_MODEL = 'fake-qwen'
$env:COMPUTE_BACKGROUND_ENABLED = 'false'
$env:ALLOW_USER_COMPUTE_START = 'false'

function LockInfo {
  $path = Join-Path $root 'runtime\backend.lock'
  if (-not (Test-Path $path)) { return $null }
  try { return Get-Content $path -Raw | ConvertFrom-Json } catch { return $null }
}
function BackendPids {
  @(Get-CimInstance Win32_Process -Filter "Name='alex-backend.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like "*$stage*" -or $_.ExecutablePath -like "*$stage*" })
}
function WaitHealthy([int]$seconds) {
  $start = Get-Date
  while (((Get-Date) - $start).TotalSeconds -lt $seconds) {
    $lock = LockInfo
    if ($lock -and $lock.port) {
      try {
        $r = Invoke-RestMethod -Uri ("http://127.0.0.1:" + $lock.port + "/health") -TimeoutSec 3
        if ($r.status -eq 'ok') { return [int](((Get-Date) - $start).TotalSeconds) }
      } catch { }
    }
    Start-Sleep -Milliseconds 400
  }
  return -1
}

Write-Output 'PHASE1 first launch (backup + 0017 -> 0018 migration)'
$p1 = Start-Process -FilePath (Join-Path $app 'alex-llm.exe') -WorkingDirectory $app -PassThru
Write-Output ("APP1_PID " + $p1.Id)
$h1 = WaitHealthy 180
Write-Output ("HEALTH1_SECONDS " + $h1)
if ($h1 -lt 0) { $failures.Add('first launch never became healthy') }
$lock1 = LockInfo
Write-Output ("LOCK1 " + ($lock1 | ConvertTo-Json -Compress))
$back1 = @(BackendPids)
Write-Output ("BACKEND_BEFORE_KILL count=" + $back1.Count + " pids=" + (($back1 | ForEach-Object { $_.ProcessId }) -join ',') + " parents=" + (($back1 | ForEach-Object { $_.ParentProcessId }) -join ','))
if ($back1.Count -ne 1) { $failures.Add('the first launch does not own exactly one backend') }

Write-Output 'PHASE2 force-kill the desktop only'
Stop-Process -Id $p1.Id -Force -ErrorAction SilentlyContinue
$goneAt = -1
$start = Get-Date
while (((Get-Date) - $start).TotalSeconds -lt 10) {
  if (@(BackendPids).Count -eq 0) { $goneAt = [math]::Round(((Get-Date) - $start).TotalSeconds, 2); break }
  Start-Sleep -Milliseconds 250
}
Write-Output ("SIDECAR_GONE_AFTER_SECONDS " + $goneAt)
if ($goneAt -lt 0) { $failures.Add('the sidecar survived the force-killed desktop') }
$portListening = [bool](Get-NetTCPConnection -LocalPort $lock1.port -State Listen -ErrorAction SilentlyContinue)
Write-Output ("PORT_AFTER_KILL_LISTENING " + $portListening)
if ($portListening) { $failures.Add('the port is still bound after the force-kill') }
Start-Sleep -Seconds 2

Write-Output 'PHASE3 relaunch'
$p2 = Start-Process -FilePath (Join-Path $app 'alex-llm.exe') -WorkingDirectory $app -PassThru
Write-Output ("APP2_PID " + $p2.Id)
$h2 = WaitHealthy 180
Write-Output ("HEALTH2_SECONDS " + $h2)
if ($h2 -lt 0) { $failures.Add('the relaunch never became healthy') }
$lock2 = LockInfo
Write-Output ("LOCK2 " + ($lock2 | ConvertTo-Json -Compress))
$back2 = @(BackendPids)
Write-Output ("BACKEND_AFTER_RELAUNCH count=" + $back2.Count + " pids=" + (($back2 | ForEach-Object { $_.ProcessId }) -join ','))
if ($back2.Count -ne 1) { $failures.Add('the relaunch does not own exactly one backend') }

Write-Output 'PHASE4 third launch after another force-kill'
Stop-Process -Id $p2.Id -Force -ErrorAction SilentlyContinue
$start = Get-Date
while (((Get-Date) - $start).TotalSeconds -lt 10) {
  if (@(BackendPids).Count -eq 0) { break }
  Start-Sleep -Milliseconds 250
}
$p3 = Start-Process -FilePath (Join-Path $app 'alex-llm.exe') -WorkingDirectory $app -PassThru
Write-Output ("APP3_PID " + $p3.Id)
$h3 = WaitHealthy 120
Write-Output ("HEALTH3_SECONDS " + $h3)
if ($h3 -lt 0) { $failures.Add('the third launch never became healthy') }

Stop-Process -Id $p3.Id -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 5
$left = @(BackendPids)
Write-Output ("LEFTOVER_BACKENDS " + $left.Count)
if ($left.Count -ne 0) { $failures.Add('a backend survived the last desktop') }
$left | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

Write-Output ("DB_AT_END exists=" + (Test-Path $db) + " bytes=" + $(if (Test-Path $db) { (Get-Item $db).Length } else { 0 }))
$backups = @(Get-ChildItem (Join-Path $root 'backups') -Recurse -File -ErrorAction SilentlyContinue)
Write-Output ("BACKUP_FILES " + $backups.Count)
Write-Output '--- supervisor.jsonl ---'
$sup = Join-Path $root 'logs\supervisor.jsonl'
if (Test-Path $sup) { Get-Content $sup -Tail 60 } else { Write-Output 'MISSING' }
Write-Output '--- backend.log phase markers ---'
$blog = Join-Path $root 'logs\backend.log'
if (Test-Path $blog) { Select-String -Path $blog -Pattern 'startup_phase=|migration_ok|Uvicorn running|pre_upgrade' | ForEach-Object { $_.Line } }
else { Write-Output 'MISSING' }

if ($failures.Count -eq 0) {
  Write-Output 'HOST_RELAUNCH_PASS'
  exit 0
}
$failures | ForEach-Object { Write-Output ("FAILURE " + $_) }
Write-Output 'HOST_RELAUNCH_FAIL'
exit 1
