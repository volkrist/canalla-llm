# In-guest CLEAN-INSTALL acceptance for Canalla LLM 1.2.7.
# Runs inside the disposable Windows 11 VM. Never touches the host or production.
# Writes a single machine-readable log to the shared folder.
$ErrorActionPreference = 'Stop'
$share = '\\VBOXSVR\payload'
$install = Join-Path $env:LOCALAPPDATA 'Programs\Canalla LLM'
$legacy = Join-Path $env:LOCALAPPDATA 'Programs\Alex LLM'
$dataRoot = Join-Path $env:LOCALAPPDATA 'Alex LLM'
$out = Join-Path $share 'clean-evidence'
New-Item -ItemType Directory -Force -Path $out | Out-Null
$log = New-Object System.Collections.Generic.List[string]

function Say($text) { $log.Add([string]$text); Write-Output $text }

function Health($label, $port) {
  for ($i = 0; $i -lt 40; $i++) {
    Start-Sleep -Seconds 2
    try {
      $r = Invoke-RestMethod -Uri "http://127.0.0.1:$port/health" -TimeoutSec 3
      if ($r.status -eq 'ok') { Say "HEALTH $label product=$($r.product) version=$($r.version)"; return $r }
    } catch { }
  }
  Say "HEALTH $label failed"
  return $null
}

# ---------------------------------------------------------------- stage 0: prove clean
Say 'STAGE 0 clean state'
Say "PRE_INSTALL_PROGRAM_EXISTS $([bool](Test-Path $install))"
Say "PRE_INSTALL_LEGACY_EXISTS $([bool](Test-Path $legacy))"
Say "PRE_INSTALL_DATA_ROOT $([bool](Test-Path $dataRoot))"
$preReg = Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*' -ErrorAction SilentlyContinue |
  Where-Object { $_.DisplayName -like '*Canalla*' -or $_.DisplayName -like '*Alex LLM*' }
Say "PRE_INSTALL_REGISTRY_ENTRIES $(@($preReg).Count)"
Say "WINDOWS_VERSION $((Get-CimInstance Win32_OperatingSystem).Caption) build $((Get-CimInstance Win32_OperatingSystem).BuildNumber)"
Say "SESSION_USER $env:USERNAME interactive $([Environment]::UserInteractive)"

# ---------------------------------------------------------------- stage 1: install
Say 'STAGE 1 run the 1.2.7 installer (silent)'
$setup = Join-Path $share 'Canalla LLM_1.2.7_x64-setup.exe'
Say "INSTALLER_SHA256 $((Get-FileHash $setup -Algorithm SHA256).Hash.ToLower())"
$proc = Start-Process -FilePath $setup -ArgumentList '/S' -Wait -PassThru
Say "INSTALLER_EXIT $($proc.ExitCode)"
Start-Sleep -Seconds 6
Say "INSTALLED_PROGRAM_EXISTS $([bool](Test-Path $install))"
$exe = Join-Path $install 'alex-llm.exe'
if (Test-Path $exe) {
  Say "INSTALLED_EXE_VERSION $((Get-Item $exe).VersionInfo.ProductVersion)"
  Say "INSTALLED_EXE_SHA256 $((Get-FileHash $exe -Algorithm SHA256).Hash.ToLower())"
}
$sidecar = Join-Path $install 'sidecar\alex-backend\alex-backend.exe'
Say "SIDECAR_EXISTS $([bool](Test-Path $sidecar))"
Say "TOR_PRESENT $([bool](Test-Path (Join-Path $install 'runtime\tor\tor.exe')))"
Say "HOST_LOOP_PRESENT $([bool](Test-Path (Join-Path $install 'alex-host-loop.exe')))"
$reg = Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*' -ErrorAction SilentlyContinue |
  Where-Object { $_.DisplayName -like '*Canalla*' }
foreach ($row in @($reg)) {
  Say "REGISTRY $($row.DisplayName) | $($row.DisplayVersion) | $($row.InstallLocation)"
  if ($row.DisplayIcon) { Say "REGISTRY_ICON $($row.DisplayIcon)" }
}
$shortcut = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Canalla LLM.lnk'
Say "DESKTOP_SHORTCUT $([bool](Test-Path $shortcut))"
$startMenu = Get-ChildItem (Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs') -Recurse -Filter '*Canalla*.lnk' -ErrorAction SilentlyContinue
Say "START_MENU_LINKS $(@($startMenu).Count)"

# ---------------------------------------------------------------- stage 2: first run
Say 'STAGE 2 first run in the real window'
$app = Start-Process -FilePath $exe -PassThru
Say "APP_PID $($app.Id)"
Start-Sleep -Seconds 10
$health = Health 'first-run' 8000
if (-not $health) { $health = Health 'first-run-alt' 8001 }
Say "DATA_ROOT_CREATED $([bool](Test-Path $dataRoot))"
$db = Join-Path $dataRoot 'data\alex.db'
Say "DATABASE_CREATED $([bool](Test-Path $db))"
if (Test-Path $db) { Say "DATABASE_BYTES $((Get-Item $db).Length)" }
Say "WINDOW_TITLES $((Get-Process | Where-Object { $_.MainWindowTitle } | Select-Object -ExpandProperty MainWindowTitle) -join ' | ')"

# ---------------------------------------------------------------- stage 3: close and reopen
Say 'STAGE 3 close and start again'
Get-Process -Name 'alex-llm' -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep -Seconds 5
Say "PORT_8000_AFTER_CLOSE $([bool](Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue))"
$app2 = Start-Process -FilePath $exe -PassThru
Say "APP_PID_2 $($app2.Id)"
$health2 = Health 'second-run' 8000
if (-not $health2) { $health2 = Health 'second-run-alt' 8001 }
Say "DATABASE_SURVIVED $([bool](Test-Path $db))"
Get-Process -Name 'alex-llm' -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep -Seconds 4
Say "NO_LEFTOVER_ALEX_LLM $([bool](-not (Get-Process -Name 'alex-llm' -ErrorAction SilentlyContinue)))"

# ---------------------------------------------------------------- stage 4: uninstall
Say 'STAGE 4 uninstall'
$uninstaller = Join-Path $install 'uninstall.exe'
Say "UNINSTALLER_EXISTS $([bool](Test-Path $uninstaller))"
$up = Start-Process -FilePath $uninstaller -ArgumentList '/S' -Wait -PassThru
Say "UNINSTALL_EXIT $($up.ExitCode)"
Start-Sleep -Seconds 10
Say "PROGRAM_DIR_AFTER $([bool](Test-Path $install))"
Say "DATA_ROOT_AFTER $([bool](Test-Path $dataRoot))"
$regAfter = Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*' -ErrorAction SilentlyContinue |
  Where-Object { $_.DisplayName -like '*Canalla*' }
Say "REGISTRY_AFTER $(@($regAfter).Count)"
Say "LEFTOVER_PROCESSES_AFTER $(@(Get-Process -Name 'alex-llm','alex-backend','alex-host-loop','tor' -ErrorAction SilentlyContinue).Count)"
Say 'DONE'

$log | Set-Content (Join-Path $out 'clean-accept.log') -Encoding UTF8
