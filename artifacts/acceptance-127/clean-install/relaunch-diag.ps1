$ErrorActionPreference = 'Continue'
$exe = 'C:\Users\Volkr\Documents\Codex\2026-09-13\x20\outputs\worktrees\alex-llm\ozone-daisy\alex-llm\apps\desktop\src-tauri\sidecar\alex-backend\alex-backend.exe'
$root = Join-Path $env:TEMP 'canalla-relaunch-diag'
$env:ALEX_LLM_DATA_DIR = $root
$env:ALEX_BACKEND_PORT = '8137'
$env:ALEX_LLM_ENV = 'test'

function Wait-Health([int]$seconds) {
  $start = Get-Date
  while (((Get-Date) - $start).TotalSeconds -lt $seconds) {
    try {
      $r = Invoke-RestMethod -Uri 'http://127.0.0.1:8137/health' -TimeoutSec 3
      if ($r.status -eq 'ok') {
        return [int](((Get-Date) - $start).TotalSeconds)
      }
    } catch { }
    Start-Sleep -Milliseconds 500
  }
  return -1
}

Write-Host "ROOT $root"
$p1 = Start-Process -FilePath $exe -PassThru -WindowStyle Hidden
Write-Host "START1_PID $($p1.Id)"
Write-Host "HEALTH1_SECONDS $(Wait-Health 90)"
$backend = @(Get-Process -Name 'alex-backend' -ErrorAction SilentlyContinue)
Write-Host "BACKENDS_BEFORE_KILL $($backend.Count) PIDS $(($backend | ForEach-Object { $_.Id }) -join ',')"
$p1.Refresh()
Write-Host "PARENT_ALIVE_BEFORE_KILL $(-not $p1.HasExited)"
# Mimic the desktop force-kill: kill the parent only, the child backend is not touched.
Stop-Process -Id $p1.Id -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 6
$still = @(Get-Process -Name 'alex-backend' -ErrorAction SilentlyContinue)
Write-Host "BACKENDS_AFTER_PARENT_KILL $($still.Count) PIDS $(($still | ForEach-Object { $_.Id }) -join ',')"
$port = [bool](Get-NetTCPConnection -LocalPort 8137 -State Listen -ErrorAction SilentlyContinue)
Write-Host "PORT_AFTER_KILL $port"

$p2 = Start-Process -FilePath $exe -PassThru -WindowStyle Hidden
Write-Host "START2_PID $($p2.Id)"
$h2 = Wait-Health 90
Write-Host "HEALTH2_SECONDS $h2"
$log = Join-Path $root 'logs\backend.log'
if (Test-Path $log) {
  Write-Host '--- backend.log tail ---'
  Get-Content $log -Tail 40
}
Get-Process -Name 'alex-backend' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Stop-Process -Id $p2.Id -Force -ErrorAction SilentlyContinue
Write-Host 'DIAG_DONE'
