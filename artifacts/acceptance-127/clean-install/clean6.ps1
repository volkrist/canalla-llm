# Clean-VM acceptance for the final 1.2.7 artifact, focused on the force-kill/relaunch defect.
#
# Differences from the earlier clean2 script, all of them about measuring the right thing:
#   * health is probed on the port the product itself recorded in runtime/backend.lock, not on a
#     guessed 8000/8001/8010 triple;
#   * every phase records the desktop PID, the sidecar PID and the sidecar's parent PID, so an
#     orphan is visible instead of inferred;
#   * logs/supervisor.jsonl is uploaded (spawn_owned/job_assigned is what the fix depends on);
#   * logs/backend.log phase markers (startup_phase=...) say exactly where a startup stopped;
#   * both a force-kill and a graceful close are measured.
$ErrorActionPreference = 'Continue'
$base = 'http://10.0.2.2:8765'
$setup = Join-Path $env:TEMP 'Canalla-127-final-setup.exe'
$install = Join-Path $env:LOCALAPPDATA 'Programs\Canalla LLM'
$dataRoot = Join-Path $env:LOCALAPPDATA 'Alex LLM'
$lockPath = Join-Path $dataRoot 'runtime\backend.lock'
$log = New-Object System.Collections.Generic.List[string]

function Say($text) {
  $line = [string]$text
  $log.Add($line)
  Write-Host $line
  try { Invoke-WebRequest -Uri "$base/clean2-log" -Method Post -Body ($log -join "`r`n") -ContentType 'text/plain' -UseBasicParsing -TimeoutSec 10 | Out-Null } catch { }
}

function LockPort {
  if (-not (Test-Path $lockPath)) { return 0 }
  try { return [int]((Get-Content $lockPath -Raw | ConvertFrom-Json).port) } catch { return 0 }
}

function Sidecars {
  @(Get-CimInstance Win32_Process -Filter "Name='alex-backend.exe'" -ErrorAction SilentlyContinue)
}

function WaitHealth([string]$label, [int]$seconds) {
  $start = Get-Date
  while (((Get-Date) - $start).TotalSeconds -lt $seconds) {
    $port = LockPort
    if ($port -gt 0) {
      try {
        $r = Invoke-RestMethod -Uri ("http://127.0.0.1:" + $port + "/health") -TimeoutSec 3
        if ($r.status -eq 'ok') {
          $elapsed = [int](((Get-Date) - $start).TotalSeconds)
          Say ("HEALTH " + $label + " port=" + $port + " product=" + $r.product + " version=" + $r.version + " seconds=" + $elapsed)
          return $true
        }
      } catch { }
    }
    Start-Sleep -Milliseconds 500
  }
  Say ("HEALTH " + $label + " failed after " + $seconds + "s lock_port=" + (LockPort))
  return $false
}

Say 'STAGE 0 clean state'
Say "WINDOWS $((Get-CimInstance Win32_OperatingSystem).Caption) build $((Get-CimInstance Win32_OperatingSystem).BuildNumber)"
Say "PRE_PROGRAM_EXISTS $([bool](Test-Path $install))"
Say "PRE_DATA_ROOT $([bool](Test-Path $dataRoot))"
Say "PRE_PROCESSES $((@(Get-Process -Name 'alex-llm', 'alex-backend' -ErrorAction SilentlyContinue)).Count)"

Say 'STAGE 1 download the installer under test'
Invoke-WebRequest -Uri "$base/setup.exe" -OutFile $setup -UseBasicParsing -TimeoutSec 600
Say "DOWNLOADED_BYTES $((Get-Item $setup).Length)"
Say "DOWNLOADED_SHA256 $((Get-FileHash $setup -Algorithm SHA256).Hash.ToLower())"

Say 'STAGE 2 silent install'
$proc = Start-Process -FilePath $setup -ArgumentList '/S' -Wait -PassThru
Say "INSTALLER_EXIT $($proc.ExitCode)"
Start-Sleep -Seconds 8
$exe = Join-Path $install 'alex-llm.exe'
Say "INSTALLED_PROGRAM $([bool](Test-Path $exe))"
if (Test-Path $exe) {
  Say "INSTALLED_EXE size=$((Get-Item $exe).Length) sha256=$((Get-FileHash $exe -Algorithm SHA256).Hash.ToLower()) version=$((Get-Item $exe).VersionInfo.ProductVersion)"
  $bytes = [System.IO.File]::ReadAllBytes($exe)
  $text = [System.Text.Encoding]::ASCII.GetString($bytes)
  Say "EXE_HAS_GATEWAY_URL $($text.Contains('https://gateway.12testers.store'))"
}
$sidecarExe = Join-Path $install 'sidecar\alex-backend\alex-backend.exe'
Say "INSTALLED_SIDECAR size=$(if (Test-Path $sidecarExe) { (Get-Item $sidecarExe).Length } else { 0 }) sha256=$(if (Test-Path $sidecarExe) { (Get-FileHash $sidecarExe -Algorithm SHA256).Hash.ToLower() } else { 'missing' })"
$stamp = Join-Path $install 'sidecar\alex-backend\build-stamp.json'
if (Test-Path $stamp) { Say "SIDECAR_STAMP $((Get-Content $stamp -Raw) -replace '\s+', ' ')" }
$reg = @(Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*' -ErrorAction SilentlyContinue |
  Where-Object { $_.DisplayName -like '*Canalla*' })
Say "REGISTRY_ENTRIES_AFTER $($reg.Count)"
$desktop = [Environment]::GetFolderPath('Desktop')
Say "DESKTOP_SHORTCUT $([bool](Test-Path (Join-Path $desktop 'Canalla LLM.lnk')))"

if (-not (Test-Path $exe)) { Say 'ABORT: nothing installed'; Say 'DONE'; exit 1 }

Say 'STAGE 3 first run'
$app = Start-Process -FilePath $exe -PassThru
Say "APP1_PID $($app.Id)"
$null = WaitHealth 'first-run' 240
$back = Sidecars
Say "SIDECARS_FIRST count=$($back.Count) pids=$(($back | ForEach-Object { $_.ProcessId }) -join ',') parents=$(($back | ForEach-Object { $_.ParentProcessId }) -join ',')"
Say "SIDECAR_PARENT_IS_APP $([bool](@($back | Where-Object { $_.ParentProcessId -eq $app.Id }).Count -gt 0))"
$db = Join-Path $dataRoot 'data\alex.db'
Say "DATABASE_CREATED $([bool](Test-Path $db))"
Say "WINDOW_TITLES $((Get-Process | Where-Object { $_.MainWindowTitle } | Select-Object -ExpandProperty MainWindowTitle) -join ' | ')"

Say 'STAGE 4 force-kill the desktop only'
Stop-Process -Id $app.Id -Force -ErrorAction SilentlyContinue
$gone = -1
$start = Get-Date
while (((Get-Date) - $start).TotalSeconds -lt 15) {
  if ((Sidecars).Count -eq 0) { $gone = [math]::Round(((Get-Date) - $start).TotalSeconds, 2); break }
  Start-Sleep -Milliseconds 250
}
Say "SIDECAR_GONE_AFTER_SECONDS $gone"
$port = LockPort
Say "PORT_AFTER_KILL_LISTENING $([bool](Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue))"
if ((Sidecars).Count -gt 0) {
  Say "ORPHAN_SIDECARS $((Sidecars | ForEach-Object { $_.ProcessId }) -join ',')"
  Sidecars | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}

Say 'STAGE 5 relaunch after the force-kill'
$app2 = Start-Process -FilePath $exe -PassThru
Say "APP2_PID $($app2.Id)"
$ok2 = WaitHealth 'second-run' 300
Say "DATABASE_SURVIVED $([bool](Test-Path $db))"
Say "SECOND_RUN_OK $ok2"

Say 'STAGE 6 graceful close and third launch'
$closed = $false
try { $closed = (Get-Process -Id $app2.Id).CloseMainWindow() } catch { }
Say "CLOSE_MAIN_WINDOW $closed"
$exited = $false
$start = Get-Date
while (((Get-Date) - $start).TotalSeconds -lt 20) {
  if (-not (Get-Process -Id $app2.Id -ErrorAction SilentlyContinue)) { $exited = $true; break }
  Start-Sleep -Milliseconds 250
}
Say "APP2_EXITED_ON_CLOSE $exited"
if (-not $exited) { Stop-Process -Id $app2.Id -Force -ErrorAction SilentlyContinue }
Start-Sleep -Seconds 3
Say "SIDECARS_AFTER_CLOSE $((Sidecars).Count)"
$app3 = Start-Process -FilePath $exe -PassThru
Say "APP3_PID $($app3.Id)"
$ok3 = WaitHealth 'third-run' 240
Say "THIRD_RUN_OK $ok3"

Say 'STAGE 7 history and settings survive'
$db = Join-Path $dataRoot 'data\alex.db'
Say "DB_AFTER_RELAUNCH bytes=$(if (Test-Path $db) { (Get-Item $db).Length } else { 0 })"
$backups = @(Get-ChildItem (Join-Path $dataRoot 'backups') -Recurse -File -ErrorAction SilentlyContinue)
Say "BACKUP_FILES $($backups.Count)"

Say 'STAGE 8 upload diagnostics'
$sup = Join-Path $dataRoot 'logs\supervisor.jsonl'
if (Test-Path $sup) {
  Get-Content $sup -Tail 80 | ForEach-Object { Say ("SUP " + $_) }
} else { Say 'SUP MISSING' }
$blog = Join-Path $dataRoot 'logs\backend.log'
if (Test-Path $blog) {
  Select-String -Path $blog -Pattern 'startup_phase=|migration_ok|Uvicorn running' | Select-Object -Last 40 | ForEach-Object { Say ("PHASE " + $_.Line) }
} else { Say 'PHASE MISSING' }

Say 'STAGE 9 close and uninstall'
Get-Process -Id $app3.Id -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 5
Say "LEFTOVER_PROCESSES_AFTER_CLOSE $((@(Get-Process -Name 'alex-llm', 'alex-backend', 'alex-host-loop', 'tor' -ErrorAction SilentlyContinue)).Count)"
$uninstaller = Join-Path $install 'uninstall.exe'
Say "UNINSTALLER_EXISTS $([bool](Test-Path $uninstaller))"
if (Test-Path $uninstaller) {
  $up = Start-Process -FilePath $uninstaller -ArgumentList '/S' -Wait -PassThru
  Say "UNINSTALL_EXIT $($up.ExitCode)"
}
Start-Sleep -Seconds 12
Say "PROGRAM_DIR_AFTER $([bool](Test-Path $install))"
Say "DATA_ROOT_AFTER $([bool](Test-Path $dataRoot))"
$regAfter = @(Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*' -ErrorAction SilentlyContinue |
  Where-Object { $_.DisplayName -like '*Canalla*' })
Say "REGISTRY_AFTER $($regAfter.Count)"
Say "LEFTOVER_PROCESSES_AFTER $((@(Get-Process -Name 'alex-llm', 'alex-backend', 'alex-host-loop', 'tor' -ErrorAction SilentlyContinue)).Count)"
Say 'DONE'
