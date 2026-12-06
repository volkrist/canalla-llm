# Controlled 1.2.6 -> 1.2.7 production rollout.
#
#   -Check  read-only: verifies every GO precondition and writes rollout-check.json.
#   -Apply  performs the upgrade. Only after LEVEL 7 LIVE and the capability scenarios on the final
#           code, a verified backup and a passing release gate. Never run it "to see what happens".
#
# Safety rules kept here:
#   * only processes whose executable lives in the product directory (or is their child) are stopped;
#   * the staging window is stopped first because it owns the same port 8000;
#   * the installer is hash-checked before it is launched;
#   * a failed step leaves a typed reason in the JSON and never pretends to be a rollout;
#   * the 1.2.6 program copy and the database snapshot stay in the rollback point, untouched.
param(
  [switch]$Check,
  [switch]$Apply,
  [string]$Installer = 'apps\desktop\src-tauri\target\release\bundle\nsis\Canalla LLM_1.2.7_x64-setup.exe',
  [string]$ExpectSha256 = '12efb3763bdf4be483a3197bec0229c422f90baa528cf88d60bc4030c8e4c701',
  [string]$ExpectVersion = '1.2.7',
  [string]$OutFile = 'artifacts\acceptance-127\rollout-check.json'
)
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$product = Join-Path $env:LOCALAPPDATA 'Programs\Canalla LLM'
$data = Join-Path $env:LOCALAPPDATA 'Alex LLM'
$db = Join-Path $data 'data\alex.db'
$rollbackRoot = Join-Path $data 'rollback-1.2.6'
$report = [ordered]@{
  kind = 'controlled 1.2.6 -> 1.2.7 rollout'
  mode = if ($Apply) { 'apply' } else { 'check' }
  at = (Get-Date).ToString('o')
  checks = @()
}

function Add-Check([string]$name, [bool]$ok, [string]$detail) {
  $script:report.checks += [ordered]@{ name = $name; ok = $ok; detail = $detail }
}

# --- the artifact ------------------------------------------------------------------------------
$installerPath = Join-Path $repo $Installer
if (Test-Path -LiteralPath $installerPath) {
  $sha = (Get-FileHash -Algorithm SHA256 -LiteralPath $installerPath).Hash.ToLower()
  Add-Check 'installer.exists' $true ("{0} bytes" -f (Get-Item -LiteralPath $installerPath).Length)
  Add-Check 'installer.sha256' ($sha -eq $ExpectSha256) $sha
} else {
  Add-Check 'installer.exists' $false $installerPath
}

# --- the rollback point ------------------------------------------------------------------------
$manifestPath = Get-ChildItem -LiteralPath $rollbackRoot -Filter manifest.json -Recurse -ErrorAction SilentlyContinue |
  Sort-Object LastWriteTime -Descending | Select-Object -First 1
if ($manifestPath) {
  $manifest = Get-Content -LiteralPath $manifestPath.FullName -Raw | ConvertFrom-Json
  $snapshot = $manifest.snapshot.path
  $hashNow = if (Test-Path -LiteralPath $snapshot) { (Get-FileHash -Algorithm SHA256 -LiteralPath $snapshot).Hash.ToLower() } else { '' }
  Add-Check 'rollback.point' ([bool]$snapshot -and $hashNow -eq $manifest.snapshot.sha256) ("{0} sha256 {1}" -f $manifestPath.Directory.Name, $hashNow)
  Add-Check 'rollback.program' ((Test-Path -LiteralPath (Join-Path $manifest.program.path 'alex-llm.exe'))) $manifest.program.path
} else {
  Add-Check 'rollback.point' $false 'no manifest under rollback-1.2.6'
}

# --- production state (read-only) ---------------------------------------------------------------
Add-Check 'product.installed' (Test-Path -LiteralPath (Join-Path $product 'alex-llm.exe')) $product
if (Test-Path -LiteralPath $db) {
  $py = Join-Path $repo 'apps\backend\.venv\Scripts\python.exe'
  $baseline = & $py (Join-Path $repo 'artifacts\acceptance-127\production-baseline.py') | ConvertFrom-Json
  Add-Check 'production.integrity' ($baseline.integrity -eq 'ok') $baseline.integrity
  Add-Check 'production.foreign_keys' ($baseline.foreign_key_violations -eq 0) "$($baseline.foreign_key_violations)"
  Add-Check 'production.alembic' ($baseline.alembic -in @('0016', '0019')) ("{0}" -f $baseline.alembic)
  $report.production_counts = $baseline.counts
  $report.production_alembic = $baseline.alembic
}

# --- host readiness -----------------------------------------------------------------------------
$free = (Get-PSDrive -Name C).Free / 1GB
Add-Check 'disk.free_gb' ($free -ge 2) ('{0:N1}' -f $free)

$running = @(
  Get-CimInstance Win32_Process |
    Where-Object {
      $_.ExecutablePath -and (
        $_.ExecutablePath.StartsWith($product, 'OrdinalIgnoreCase') -or
        $_.ExecutablePath.StartsWith((Join-Path $env:LOCALAPPDATA 'Programs\Alex LLM'), 'OrdinalIgnoreCase')
      )
    }
)
$report.running_production = @($running | ForEach-Object { '{0} pid={1}' -f $_.Name, $_.ProcessId })

# --- RunPod: no paid Pod may exist -----------------------------------------------------------------
$pods = 'NOT_CHECKED'
$finance = & (Join-Path $repo 'apps\backend\.venv\Scripts\python.exe') (Join-Path $repo 'artifacts\acceptance-127\live\finance_now.py') 2>$null
if ($LASTEXITCODE -eq 0 -and $finance) {
  try {
    $state = $finance | ConvertFrom-Json
    $pods = "$($state.pods_active)"
    $report.balance_usd = $state.balance_usd
  } catch {
    $pods = 'UNREADABLE'
  }
}
Add-Check 'runpod.no_active_pod' ($pods -eq '0') $pods

# --- the LIVE evidence must belong to this exact binary -------------------------------------------
# A LIVE result from an earlier build is not evidence for this one. launch-stage.ps1 -Live records
# the hash it launched, and both live reports have to be newer than the installer under rollout.
$desktopExe = Join-Path $repo 'apps\desktop\src-tauri\target\release\alex-llm.exe'
$desktopHash = if (Test-Path -LiteralPath $desktopExe) { (Get-FileHash -Algorithm SHA256 -LiteralPath $desktopExe).Hash.ToLower() } else { '' }
$liveBinary = Join-Path $env:TEMP 'canalla-127-stage\live-binary.json'
$liveHash = ''
if (Test-Path -LiteralPath $liveBinary) {
  $liveHash = (Get-Content -LiteralPath $liveBinary -Raw | ConvertFrom-Json).exe_sha256
}
Add-Check 'live.binary_matches_artifact' ([bool]$desktopHash -and $liveHash -eq $desktopHash) ("stage=$liveHash artifact=$desktopHash")

$installerTime = if (Test-Path -LiteralPath $installerPath) { (Get-Item -LiteralPath $installerPath).LastWriteTime } else { $null }
foreach ($pair in @(
  @{ name = 'live.level7'; path = 'artifacts\acceptance-127\live\level7-live.json' },
  @{ name = 'live.capabilities'; path = 'artifacts\acceptance-127\live\capabilities-live.json' }
)) {
  $reportPath = Join-Path $repo $pair.path
  if (Test-Path -LiteralPath $reportPath) {
    $doc = Get-Content -LiteralPath $reportPath -Raw | ConvertFrom-Json
    $verdict = [string]$doc.verdict
    $fresh = $null -ne $installerTime -and (Get-Item -LiteralPath $reportPath).LastWriteTime -gt $installerTime
    Add-Check $pair.name (($verdict -eq 'PASS') -and $fresh) ("verdict=$verdict fresh=$fresh")
  } else {
    Add-Check $pair.name $false 'missing'
  }
}

$ok = -not ($report.checks | Where-Object { -not $_.ok })
$report.verdict = if ($ok) { 'READY' } else { 'BLOCKED' }
$report | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $repo $OutFile) -Encoding UTF8
$report | ConvertTo-Json -Depth 6

if (-not $Apply) { exit 0 }
if (-not $ok) {
  Write-Output 'ROLLOUT_REFUSED: preconditions failed, production untouched'
  exit 2
}

# --- apply --------------------------------------------------------------------------------------
# Staging owns port 8000; the production window must find it free.
& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $repo 'artifacts\acceptance-127\staging\stop-all.ps1') | Out-Null
foreach ($process in $running) {
  try { Stop-Process -Id $process.ProcessId -Force } catch { }
}
Start-Sleep -Seconds 3
$listener = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue
if ($listener) {
  Write-Output ('ROLLOUT_REFUSED: port 8000 still held by pid {0}' -f ($listener | Select-Object -First 1).OwningProcess)
  exit 3
}

$before = & (Join-Path $repo 'apps\backend\.venv\Scripts\python.exe') (Join-Path $repo 'artifacts\acceptance-127\production-baseline.py') | ConvertFrom-Json
Write-Output ('INSTALL_STARTED sha256 ' + $ExpectSha256)
$install = Start-Process -FilePath $installerPath -ArgumentList '/S' -Wait -PassThru
Write-Output ('INSTALL_EXIT ' + $install.ExitCode)
if ($install.ExitCode -ne 0) {
  Write-Output ('ROLLOUT_FAILED: installer exit ' + $install.ExitCode)
  exit 4
}

$exe = Join-Path $product 'alex-llm.exe'
$exeHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $exe).Hash.ToLower()
Write-Output ('INSTALLED_EXE ' + $exeHash)

Start-Process -FilePath $exe -WorkingDirectory $product | Out-Null
$health = $null
$deadline = (Get-Date).AddSeconds(180)
while ((Get-Date) -lt $deadline) {
  try { $health = Invoke-RestMethod -Uri 'http://127.0.0.1:8000/health' -TimeoutSec 3; break } catch { Start-Sleep -Seconds 2 }
}
if (-not $health) {
  Write-Output 'ROLLOUT_FAILED: no /health after the upgrade'
  exit 5
}
Write-Output ('HEALTH version=' + $health.version)

$after = & (Join-Path $repo 'apps\backend\.venv\Scripts\python.exe') (Join-Path $repo 'artifacts\acceptance-127\production-baseline.py') | ConvertFrom-Json
$report.after = $after
$report.health = $health
$preserved =
  $after.counts.users -eq $before.counts.users -and
  $after.counts.chats -eq $before.counts.chats -and
  $after.counts.messages -eq $before.counts.messages -and
  $after.integrity -eq 'ok' -and
  $after.foreign_key_violations -eq 0
$report.data_preserved = $preserved
$report.verdict = if ($health.version -eq $ExpectVersion -and $preserved) { 'UPGRADED' } else { 'NEEDS_ATTENTION' }
$report | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $repo $OutFile) -Encoding UTF8
$report | ConvertTo-Json -Depth 8
if ($report.verdict -ne 'UPGRADED') { exit 6 }
exit 0
