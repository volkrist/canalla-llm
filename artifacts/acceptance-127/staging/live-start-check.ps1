# Does `-Live` staging reach a healthy local backend, with no GPU Pod created?
# Read-only towards RunPod: nothing here asks for a model, so nothing may create a Pod.
$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
$stage = Join-Path $env:TEMP 'canalla-127-stage'
$root = Join-Path $stage 'root'
$log = Join-Path $root 'logs\backend.log'
$out = Join-Path $here 'live-start-check.json'
$report = [ordered]@{ kind = 'live staging start without a Pod'; started = (Get-Date).ToString('o') }

& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $here 'stop-all.ps1') | Out-Null
Start-Sleep -Seconds 2
$listener = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue
$report.port_free_before = -not [bool]$listener
$before = 0
if (Test-Path -LiteralPath $log) { $before = (Get-Item -LiteralPath $log).Length }

& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $here 'launch-stage.ps1') -Live | ForEach-Object { $report.launch = $_ }

$watch = [System.Diagnostics.Stopwatch]::StartNew()
$health = $null
$deadline = (Get-Date).AddSeconds(180)
while ((Get-Date) -lt $deadline) {
  try {
    $health = Invoke-RestMethod -Uri 'http://127.0.0.1:8000/health' -TimeoutSec 3
    break
  } catch {
    Start-Sleep -Milliseconds 1000
  }
}
$watch.Stop()
$report.health_wait_seconds = [Math]::Round($watch.Elapsed.TotalSeconds, 1)
$report.health = $health
$report.healthy = [bool]$health

$report.processes = @(
  Get-CimInstance Win32_Process |
    Where-Object { $_.Name -eq 'alex-llm.exe' -or ($_.Name -eq 'python.exe' -and $_.CommandLine -match 'app\.runtime_entry') } |
    ForEach-Object { '{0} pid={1} ppid={2} path={3}' -f $_.Name, $_.ProcessId, $_.ParentProcessId, $_.ExecutablePath }
)
$owner = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue |
  Select-Object -First 1 -ExpandProperty OwningProcess
$report.port8000_pid = $owner

if (Test-Path -LiteralPath $log) {
  $stream = [System.IO.File]::Open($log, 'Open', 'Read', 'ReadWrite')
  $null = $stream.Seek($before, 'Begin')
  $reader = New-Object System.IO.StreamReader($stream)
  $text = $reader.ReadToEnd()
  $reader.Close()
  $stream.Close()
  $report.startup_phases = @($text -split "`r?`n" | Where-Object { $_ -match 'startup_phase=|migration_ok|pre_upgrade_backup_ok|Traceback|ERROR' } | Select-Object -Last 40)
}

$report.verdict = if ($report.healthy) { 'PASS' } else { 'FAIL' }
$report | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $out -Encoding UTF8
$report | ConvertTo-Json -Depth 6
