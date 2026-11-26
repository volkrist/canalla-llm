# In-guest CLEAN-INSTALL acceptance for Canalla LLM 1.2.7.
# Fetched with `iwr ... | iex` from the disposable Windows 11 VM; never touches the host.
$ErrorActionPreference = 'Continue'
$base = 'http://10.0.2.2:8765'
$setup = Join-Path $env:TEMP 'Canalla-127-setup.exe'
$install = Join-Path $env:LOCALAPPDATA 'Programs\Canalla LLM'
$legacy = Join-Path $env:LOCALAPPDATA 'Programs\Alex LLM'
$dataRoot = Join-Path $env:LOCALAPPDATA 'Alex LLM'
$log = New-Object System.Collections.Generic.List[string]

function Say($text) {
  $line = [string]$text
  $log.Add($line)
  Write-Host $line
  try { $logText = ($log -join "`r`n"); Invoke-WebRequest -Uri "$base/log" -Method Post -Body $logText -ContentType 'text/plain' -UseBasicParsing -TimeoutSec 10 | Out-Null } catch { }
}

function ApiHealth($label) {
  foreach ($port in 8000, 8001, 8010) {
    for ($i = 0; $i -lt 30; $i++) {
      Start-Sleep -Seconds 2
      try {
        $r = Invoke-RestMethod -Uri "http://127.0.0.1:$port/health" -TimeoutSec 3
        if ($r.status -eq 'ok') { Say "HEALTH $label port=$port product=$($r.product) version=$($r.version)"; return $r }
      } catch { }
    }
  }
  Say "HEALTH $label failed"
  return $null
}

Say 'STAGE 0 clean state'
Say "WINDOWS $((Get-CimInstance Win32_OperatingSystem).Caption) build $((Get-CimInstance Win32_OperatingSystem).BuildNumber)"
Say "PRE_PROGRAM_EXISTS $([bool](Test-Path $install))"
Say "PRE_LEGACY_EXISTS $([bool](Test-Path $legacy))"
Say "PRE_DATA_ROOT $([bool](Test-Path $dataRoot))"
$pre = @(Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*' -ErrorAction SilentlyContinue |
  Where-Object { $_.DisplayName -like '*Canalla*' -or $_.DisplayName -like '*Alex LLM*' })
Say "PRE_REGISTRY_ENTRIES $($pre.Count)"

Say 'STAGE 1 download the installer under test'
Invoke-WebRequest -Uri "$base/setup.exe" -OutFile $setup -UseBasicParsing -TimeoutSec 300
Say "DOWNLOADED_BYTES $((Get-Item $setup).Length)"
Say "DOWNLOADED_SHA256 $((Get-FileHash $setup -Algorithm SHA256).Hash.ToLower())"

Say 'STAGE 2 silent install'
$proc = Start-Process -FilePath $setup -ArgumentList '/S' -Wait -PassThru
Say "INSTALLER_EXIT $($proc.ExitCode)"
Start-Sleep -Seconds 8
$exe = Join-Path $install 'alex-llm.exe'
Say "PROGRAM_EXISTS $([bool](Test-Path $install))"
if (Test-Path $exe) {
  Say "EXE_VERSION $((Get-Item $exe).VersionInfo.ProductVersion)"
  Say "EXE_SHA256 $((Get-FileHash $exe -Algorithm SHA256).Hash.ToLower())"
}
Say "SIDECAR_EXISTS $([bool](Test-Path (Join-Path $install 'sidecar\alex-backend\alex-backend.exe')))"
Say "HOST_LOOP_EXISTS $([bool](Test-Path (Join-Path $install 'alex-host-loop.exe')))"
Say "TOR_EXISTS $([bool](Test-Path (Join-Path $install 'runtime\tor\tor.exe')))"
$reg = @(Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*' -ErrorAction SilentlyContinue |
  Where-Object { $_.DisplayName -like '*Canalla*' })
foreach ($row in $reg) {
  Say "REGISTRY $($row.DisplayName) | $($row.DisplayVersion) | $($row.InstallLocation)"
}
Say "REGISTRY_ENTRIES_AFTER $(@($reg).Count)"
$desktop = [Environment]::GetFolderPath('Desktop')
Say "DESKTOP_SHORTCUT $([bool](Test-Path (Join-Path $desktop 'Canalla LLM.lnk')))"
Say "START_MENU_LINKS $(@(Get-ChildItem (Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs') -Recurse -Filter '*Canalla*.lnk' -ErrorAction SilentlyContinue).Count)"

if (Test-Path $exe) {
  Say 'STAGE 3 first run'
  $app = Start-Process -FilePath $exe -PassThru
  Say "APP_PID $($app.Id)"
  Start-Sleep -Seconds 12
  $null = ApiHealth 'first-run'
  Say "DATA_ROOT_CREATED $([bool](Test-Path $dataRoot))"
  $db = Join-Path $dataRoot 'data\alex.db'
  Say "DATABASE_CREATED $([bool](Test-Path $db))"
  if (Test-Path $db) { Say "DATABASE_BYTES $((Get-Item $db).Length)" }
  $titles = @(Get-Process | Where-Object { $_.MainWindowTitle } | Select-Object -ExpandProperty MainWindowTitle)
  Say "WINDOW_TITLES $($titles -join ' | ')"

  Say 'STAGE 4 close and start again'
  Get-Process -Name 'alex-llm' -ErrorAction SilentlyContinue | Stop-Process -Force
  Start-Sleep -Seconds 6
  Say "PORT_AFTER_CLOSE $([bool](Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue))"
  $app2 = Start-Process -FilePath $exe -PassThru
  Say "APP_PID_2 $($app2.Id)"
  $null = ApiHealth 'second-run'
  Say "DATABASE_SURVIVED $([bool](Test-Path $db))"
  Get-Process -Name 'alex-llm' -ErrorAction SilentlyContinue | Stop-Process -Force
  Start-Sleep -Seconds 5
  Say "NO_LEFTOVER_ALEX_LLM $([bool](-not (Get-Process -Name 'alex-llm' -ErrorAction SilentlyContinue)))"

  Say 'STAGE 5 uninstall'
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
  Say "REGISTRY_AFTER $(@($regAfter).Count)"
  Say "LEFTOVER_PROCESSES_AFTER $(@(Get-Process -Name 'alex-llm','alex-backend','alex-host-loop','tor' -ErrorAction SilentlyContinue).Count)"
} else {
  Say 'STAGES 3-5 SKIPPED: nothing was installed'
}

Say 'DONE'
