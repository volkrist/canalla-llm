# Uninstall-first clean acceptance for the REBUILT Canalla LLM 1.2.7 installer.
#
# The earlier clean-OS proof ran against the first 1.2.7 build (sha256 273dd25e…). The artifact under
# test here is the rebuilt one (sha256 393d396d…), and the guest was left with a programme because
# the hash-recheck step reinstalled it after that acceptance had finished. So this script measures
# the leftover state, removes it, proves the machine is empty again, and only then installs the new
# artifact. It never touches the host and never writes outside the disposable VM.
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
  try {
    Invoke-WebRequest -Uri "$base/clean2-log" -Method Post -Body ($log -join "`r`n") `
      -ContentType 'text/plain' -UseBasicParsing -TimeoutSec 10 | Out-Null
  } catch { }
}

function RegEntries {
  @(Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*' -ErrorAction SilentlyContinue |
    Where-Object { $_.DisplayName -like '*Canalla*' -or $_.DisplayName -like '*Alex LLM*' })
}

function RunEntries {
  $rows = @()
  $runKeys = @('HKCU:\Software\Microsoft\Windows\CurrentVersion\Run',
               'HKCU:\Software\Microsoft\Windows\CurrentVersion\RunOnce')
  foreach ($key in $runKeys) {
    $item = Get-ItemProperty $key -ErrorAction SilentlyContinue
    if ($item) {
      foreach ($prop in $item.PSObject.Properties) {
        if ($prop.Name -notlike 'PS*' -and ([string]$prop.Value) -match 'Canalla|alex-llm') {
          $rows += "$key :: $($prop.Name) = $($prop.Value)"
        }
      }
    }
  }
  $startup = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Startup'
  foreach ($file in @(Get-ChildItem $startup -ErrorAction SilentlyContinue)) {
    $rows += "STARTUP :: $($file.Name)"
  }
  return $rows
}

function Health($label) {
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

Say "WINDOWS $((Get-CimInstance Win32_OperatingSystem).Caption) build $((Get-CimInstance Win32_OperatingSystem).BuildNumber)"
Say "SESSION_USER $env:USERNAME"

# ---------------------------------------------------------------- stage 0: what is left over
Say 'STAGE 0 leftover state before this run'
Say "PRE_PROGRAM_EXISTS $([bool](Test-Path $install))"
Say "PRE_LEGACY_EXISTS $([bool](Test-Path $legacy))"
Say "PRE_DATA_ROOT $([bool](Test-Path $dataRoot))"
Say "PRE_REGISTRY_ENTRIES $(@(RegEntries).Count)"
$preExe = Join-Path $install 'alex-llm.exe'
if (Test-Path $preExe) {
  Say ("PRE_EXE size={0} sha256={1} version={2}" -f (Get-Item $preExe).Length,
    (Get-FileHash $preExe -Algorithm SHA256).Hash.ToLower(), (Get-Item $preExe).VersionInfo.ProductVersion)
}
foreach ($row in @(RunEntries)) { Say "PRE_AUTOSTART $row" }
$preProcs = @(Get-Process -Name 'alex-llm', 'alex-backend', 'alex-host-loop' -ErrorAction SilentlyContinue)
Say "PRE_PROCESSES $($preProcs.Count)"
$preProcs | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 3

# ---------------------------------------------------------------- stage 1: remove it
Say 'STAGE 1 remove the leftover installation'
$uninstaller = Join-Path $install 'uninstall.exe'
Say "UNINSTALLER_EXISTS $([bool](Test-Path $uninstaller))"
if (Test-Path $uninstaller) {
  $up = Start-Process -FilePath $uninstaller -ArgumentList '/S' -Wait -PassThru
  Say "UNINSTALL_EXIT $($up.ExitCode)"
  Start-Sleep -Seconds 10
}
Say "AFTER_UNINSTALL_PROGRAM $([bool](Test-Path $install))"
Say "AFTER_UNINSTALL_REGISTRY $(@(RegEntries).Count)"
Say "AFTER_UNINSTALL_PROCESSES $(@(Get-Process -Name 'alex-llm', 'alex-backend', 'alex-host-loop' -ErrorAction SilentlyContinue).Count)"
Say "AFTER_UNINSTALL_DATA_ROOT $([bool](Test-Path $dataRoot))"
foreach ($row in @(RunEntries)) { Say "AFTER_UNINSTALL_AUTOSTART $row" }

# ---------------------------------------------------------------- stage 2: install the artifact
Say 'STAGE 2 install the rebuilt artifact'
Invoke-WebRequest -Uri "$base/setup.exe" -OutFile $setup -UseBasicParsing -TimeoutSec 300
Say "DOWNLOADED_BYTES $((Get-Item $setup).Length)"
Say "DOWNLOADED_SHA256 $((Get-FileHash $setup -Algorithm SHA256).Hash.ToLower())"
$proc = Start-Process -FilePath $setup -ArgumentList '/S' -Wait -PassThru
Say "INSTALLER_EXIT $($proc.ExitCode)"
Start-Sleep -Seconds 8
Say "INSTALLED_PROGRAM $([bool](Test-Path $install))"
if (Test-Path $preExe) {
  Say ("INSTALLED_EXE size={0} sha256={1} version={2}" -f (Get-Item $preExe).Length,
    (Get-FileHash $preExe -Algorithm SHA256).Hash.ToLower(), (Get-Item $preExe).VersionInfo.ProductVersion)
  $bytes = [System.IO.File]::ReadAllBytes($preExe)
  $text = [System.Text.Encoding]::ASCII.GetString($bytes)
  Say "EXE_HAS_GATEWAY_URL $($text.Contains('https://gateway.12testers.store'))"
}
$sidecar = Join-Path $install 'sidecar\alex-backend\alex-backend.exe'
if (Test-Path $sidecar) {
  Say ("INSTALLED_SIDECAR size={0} sha256={1}" -f (Get-Item $sidecar).Length,
    (Get-FileHash $sidecar -Algorithm SHA256).Hash.ToLower())
}
$stamp = Join-Path $install 'sidecar\alex-backend\build-stamp.json'
if (Test-Path $stamp) { Say "SIDECAR_STAMP $((Get-Content $stamp -Raw) -replace '\s+', ' ')" }
Say "HOST_LOOP_PRESENT $([bool](Test-Path (Join-Path $install 'alex-host-loop.exe')))"
Say "TOR_PRESENT $([bool](Test-Path (Join-Path $install 'runtime\tor\tor.exe')))"
foreach ($row in @(RegEntries)) { Say "REGISTRY $($row.DisplayName) | $($row.DisplayVersion) | $($row.InstallLocation)" }
Say "REGISTRY_ENTRIES_AFTER $(@(RegEntries).Count)"
$shortcut = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Canalla LLM.lnk'
Say "DESKTOP_SHORTCUT $([bool](Test-Path $shortcut))"
Say "START_MENU_LINKS $(@(Get-ChildItem (Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs') -Recurse -Filter '*Canalla*.lnk' -ErrorAction SilentlyContinue).Count)"
foreach ($row in @(RunEntries)) { Say "INSTALLED_AUTOSTART $row" }

# ---------------------------------------------------------------- stage 3: first run
Say 'STAGE 3 first run'
$app = Start-Process -FilePath $preExe -PassThru
Say "APP_PID $($app.Id)"
Start-Sleep -Seconds 12
$null = Health 'first-run'
Say "DATA_ROOT_CREATED $([bool](Test-Path $dataRoot))"
$db = Join-Path $dataRoot 'data\alex.db'
Say "DATABASE_CREATED $([bool](Test-Path $db))"
if (Test-Path $db) { Say "DATABASE_BYTES $((Get-Item $db).Length)" }
Say "WINDOW_TITLES $((Get-Process | Where-Object { $_.MainWindowTitle } | Select-Object -ExpandProperty MainWindowTitle) -join ' | ')"

# ---------------------------------------------------------------- stage 4: close and reopen
Say 'STAGE 4 close and start again'
Get-Process -Name 'alex-llm' -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep -Seconds 6
Say "PORT_8000_AFTER_CLOSE $([bool](Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue))"
$app2 = Start-Process -FilePath $preExe -PassThru
Say "APP_PID_2 $($app2.Id)"
$null = Health 'second-run'
Say "DATABASE_SURVIVED $([bool](Test-Path $db))"
Get-Process -Name 'alex-llm' -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep -Seconds 5
Say "NO_LEFTOVER_ALEX_LLM $([bool](-not (Get-Process -Name 'alex-llm' -ErrorAction SilentlyContinue)))"

# ---------------------------------------------------------------- stage 5: uninstall
Say 'STAGE 5 uninstall'
$uninstaller2 = Join-Path $install 'uninstall.exe'
Say "UNINSTALLER_EXISTS_2 $([bool](Test-Path $uninstaller2))"
if (Test-Path $uninstaller2) {
  $up2 = Start-Process -FilePath $uninstaller2 -ArgumentList '/S' -Wait -PassThru
  Say "UNINSTALL_EXIT_2 $($up2.ExitCode)"
  Start-Sleep -Seconds 12
}
Say "PROGRAM_DIR_AFTER $([bool](Test-Path $install))"
Say "REGISTRY_AFTER $(@(RegEntries).Count)"
Say "DATA_ROOT_AFTER $([bool](Test-Path $dataRoot))"
Say "LEFTOVER_PROCESSES_AFTER $(@(Get-Process -Name 'alex-llm', 'alex-backend', 'alex-host-loop' -ErrorAction SilentlyContinue).Count)"
Say 'DONE'
