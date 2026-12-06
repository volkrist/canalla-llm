# Controlled production rollout with an independent evidence gate and automatic rollback.
#
#   -Check  read-only: recomputes every LIVE verdict from raw evidence, verifies the artifact and the
#           rollback point, and writes rollout-check.json. Nothing is changed.
#   -Apply  performs the upgrade, then verifies the installed binary, health, schema and the actual
#           record content. Any failure restores the previous program and the pre-upgrade database.
#
# Safety rules kept here:
#   * only processes whose executable lives in the product directory (or is their child) are stopped;
#   * the installer is hash-checked before it is launched;
#   * a stored "PASS" string in an evidence file is never trusted: rollout_gate.py re-derives it from
#     the task status, verification, tool calls and the exact build binding;
#   * data preservation is checked by content digests, not only by row counts;
#   * a failed step restores the rollback point and leaves a typed reason in the JSON.
param(
  [switch]$Check,
  [switch]$Apply,
  [string]$Installer = 'apps\desktop\src-tauri\target\release\bundle\nsis\Canalla LLM_1.2.7_x64-setup.exe',
  [string]$ExpectSha256 = '12efb3763bdf4be483a3197bec0229c422f90baa528cf88d60bc4030c8e4c701',
  [string]$ExpectVersion = '1.2.7',
  [string]$ExpectAlembic = '0019',
  [string]$OutFile = 'artifacts\acceptance-127\rollout-check.json',
  # Isolation for a native staging rehearsal. Empty means the real product/data paths.
  [string]$ProductDir = '',
  [string]$DataDir = '',
  [string]$RollbackRoot = '',
  [switch]$RehearseRollback
)
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$product = if ($ProductDir) { $ProductDir } else { Join-Path $env:LOCALAPPDATA 'Programs\Canalla LLM' }
$data = if ($DataDir) { $DataDir } else { Join-Path $env:LOCALAPPDATA 'Alex LLM' }
$db = Join-Path $data 'data\alex.db'
$rollbackRoot = if ($RollbackRoot) { $RollbackRoot } else { Join-Path $data 'rollback-1.2.6' }
$script:rehearsing = [bool]$RehearseRollback
$py = Join-Path $repo 'apps\backend\.venv\Scripts\python.exe'
$report = [ordered]@{
  kind = 'controlled production rollout'
  mode = if ($Apply) { 'apply' } elseif ($RehearseRollback) { 'rehearsal' } else { 'check' }
  at = (Get-Date).ToString('o')
  checks = @()
}
$outPath = if ([System.IO.Path]::IsPathRooted($OutFile)) { $OutFile } else { Join-Path $repo $OutFile }

function Add-Check([string]$name, [bool]$ok, [string]$detail) {
  $script:report.checks += [ordered]@{ name = $name; ok = $ok; detail = $detail }
}

function Stop-Product {
  & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $repo 'artifacts\acceptance-127\staging\stop-all.ps1') | Out-Null
  $targets = @(
    Get-CimInstance Win32_Process |
      Where-Object {
        $_.ExecutablePath -and (
          $_.ExecutablePath.StartsWith($product, 'OrdinalIgnoreCase') -or
          $_.ExecutablePath.StartsWith((Join-Path $env:LOCALAPPDATA 'Programs\Alex LLM'), 'OrdinalIgnoreCase')
        )
      }
  )
  foreach ($process in $targets) {
    try { Stop-Process -Id $process.ProcessId -Force -ErrorAction Stop } catch { }
  }
  Start-Sleep -Seconds 3
  $listener = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue
  return (-not $listener)
}

function Start-Product([string]$exePath) {
  Start-Process -FilePath $exePath -WorkingDirectory $product | Out-Null
  $deadline = (Get-Date).AddSeconds(180)
  while ((Get-Date) -lt $deadline) {
    try { return Invoke-RestMethod -Uri 'http://127.0.0.1:8000/health' -TimeoutSec 3 } catch { Start-Sleep -Seconds 2 }
  }
  return $null
}

function Restore-RollbackPoint([string]$reason) {
  Write-Output ('ROLLBACK_STARTED ' + $reason)
  $portFree = Stop-Product
  $programRestored = $false
  $dbRestored = $false
  if ($manifestPath) {
    $m = Get-Content -LiteralPath $manifestPath.FullName -Raw | ConvertFrom-Json
    $previousProgram = [string]$m.program.path
    if ($previousProgram -and (Test-Path -LiteralPath $previousProgram)) {
      # Copy first, so a half-removed product directory cannot eat the only good copy.
      $tmp = Join-Path $env:TEMP ('canalla-rollback-' + [guid]::NewGuid().ToString('N'))
      Copy-Item -LiteralPath $previousProgram -Destination $tmp -Recurse -Force
      if (Test-Path -LiteralPath $product) { Remove-Item -LiteralPath $product -Recurse -Force }
      New-Item -ItemType Directory -Path (Split-Path -Parent $product) -Force | Out-Null
      Copy-Item -LiteralPath $tmp -Destination $product -Recurse -Force
      Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
      $programRestored = Test-Path -LiteralPath (Join-Path $product 'alex-llm.exe')
    }
    $snapshot = [string]$m.snapshot.path
    if ($snapshot -and (Test-Path -LiteralPath $snapshot)) {
      Copy-Item -LiteralPath $snapshot -Destination $db -Force
      Remove-Item -LiteralPath ($db + '-wal') -Force -ErrorAction SilentlyContinue
      Remove-Item -LiteralPath ($db + '-shm') -Force -ErrorAction SilentlyContinue
      $dbRestored = $true
    }
  }
  $previousExe = Join-Path $product 'alex-llm.exe'
  if ($script:rehearsing) {
    # A rehearsal proves the file and database restore legs without launching an unrelated
    # executable. The real rollout's health check is the separate start leg and is exercised only
    # against the actual installed product.
    $programHash = if (Test-Path -LiteralPath $previousExe) { (Get-FileHash -Algorithm SHA256 -LiteralPath $previousExe).Hash.ToLower() } else { '' }
    $dbHash = if (Test-Path -LiteralPath $db) { (Get-FileHash -Algorithm SHA256 -LiteralPath $db).Hash.ToLower() } else { '' }
    $report.rehearsal = [ordered]@{
      program_sha256 = $programHash
      db_sha256 = $dbHash
      expected_program_sha256 = if ($manifestPath) { $manifest.program.exe_sha256 } else { '' }
      expected_db_sha256 = if ($manifestPath) { $manifest.snapshot.sha256 } else { '' }
    }
    $restored = $programRestored -and $dbRestored
    if ($manifestPath) {
      $restored = $restored -and
        ($programHash -eq ([string]$manifest.program.exe_sha256)) -and
        ($dbHash -eq ([string]$manifest.snapshot.sha256))
    }
    $report.verdict = if ($restored) { 'ROLLBACK_REHEARSED' } else { 'ROLLBACK_FAILED' }
    $report | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath $outPath -Encoding UTF8
    $report | ConvertTo-Json -Depth 10
    return
  }
  $health = if ($programRestored -and (Test-Path -LiteralPath $previousExe)) { Start-Product $previousExe } else { $null }
  $report.rollback = [ordered]@{
    reason = $reason
    port_free = $portFree
    program_restored = $programRestored
    db_restored = $dbRestored
    health_version = if ($health) { $health.version } else { '' }
  }
  $report.verdict = if ($health) { 'ROLLED_BACK' } else { 'ROLLBACK_FAILED' }
  $report | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath $outPath -Encoding UTF8
  $report | ConvertTo-Json -Depth 10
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

if ($RehearseRollback) {
  if (-not $manifestPath) {
    Write-Output 'REHEARSAL_REFUSED: no rollback manifest'
    exit 2
  }
  # A marker inside the broken product proves the restore actually replaces the tree rather than
  # leaving a half-upgraded directory in place.
  if (Test-Path -LiteralPath $product) {
    Set-Content -LiteralPath (Join-Path $product 'half_upgrade.marker') -Value 'broken' -Encoding UTF8
  }
  Restore-RollbackPoint 'rehearsal'
  if ($report.verdict -ne 'ROLLBACK_REHEARSED') { exit 6 }
  exit 0
}

# --- production state (read-only) --------------------------------------------------------------
Add-Check 'product.installed' (Test-Path -LiteralPath (Join-Path $product 'alex-llm.exe')) $product
$before = $null
if (Test-Path -LiteralPath $db) {
  $before = & $py (Join-Path $repo 'artifacts\acceptance-127\production-baseline.py') | ConvertFrom-Json
  Add-Check 'production.integrity' ($before.integrity -eq 'ok') $before.integrity
  Add-Check 'production.foreign_keys' ($before.foreign_key_violations -eq 0) "$($before.foreign_key_violations)"
  Add-Check 'production.alembic' ($before.alembic -eq $ExpectAlembic) ("{0}" -f $before.alembic)
  $report.production_counts = $before.counts
  $report.production_alembic = $before.alembic
  $report.production_content = $before.content
}

# --- host readiness ----------------------------------------------------------------------------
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

# --- RunPod: no paid Pod may exist -------------------------------------------------------------
$pods = 'NOT_CHECKED'
$finance = & $py (Join-Path $repo 'artifacts\acceptance-127\live\finance_now.py') 2>$null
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

# --- the LIVE evidence must belong to this exact binary -----------------------------------------
# A stored PASS, a fresh mtime or a different build is not evidence. The independent gate
# re-derives every scenario verdict and refuses the rollout when any of them is not a real PASS.
$desktopExe = Join-Path $repo 'apps\desktop\src-tauri\target\release\alex-llm.exe'
$desktopHash = if (Test-Path -LiteralPath $desktopExe) { (Get-FileHash -Algorithm SHA256 -LiteralPath $desktopExe).Hash.ToLower() } else { '' }
$stageExe = Join-Path $env:TEMP 'canalla-127-stage\alex-llm.exe'
$gateOut = Join-Path $repo 'artifacts\acceptance-127\rollout-gate.json'
$gateArgs = @(
  (Join-Path $repo 'artifacts\acceptance-127\live\rollout_gate.py'),
  '--repo', $repo, '--out', $gateOut
)
if (Test-Path -LiteralPath $stageExe) { $gateArgs += @('--stage-exe', $stageExe) }
$gateText = & $py @gateArgs 2>&1 | Out-String
$gateExit = $LASTEXITCODE
try { $gate = $gateText | ConvertFrom-Json } catch { $gate = $null }
$report.gate = $gate
$blocked = if ($gate) { (@($gate.blocked) -join ',') } else { $gateText.Trim() }
Add-Check 'evidence.contract' ([bool]$gate -and $gateExit -eq 0 -and $gate.verdict -eq 'READY') ("exit=$gateExit blocked=$blocked")

$ok = -not ($report.checks | Where-Object { -not $_.ok })
$report.verdict = if ($ok) { 'READY' } else { 'BLOCKED' }
$report | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath $outPath -Encoding UTF8
$report | ConvertTo-Json -Depth 10

if (-not $Apply) { exit 0 }
if (-not $ok) {
  Write-Output 'ROLLOUT_REFUSED: preconditions failed, production untouched'
  exit 2
}

# --- apply -------------------------------------------------------------------------------------
$portFree = Stop-Product
if (-not $portFree) {
  Write-Output 'ROLLOUT_REFUSED: port 8000 still held'
  exit 3
}

$before = & $py (Join-Path $repo 'artifacts\acceptance-127\production-baseline.py') | ConvertFrom-Json
Write-Output ('INSTALL_STARTED sha256 ' + $ExpectSha256)
$install = Start-Process -FilePath $installerPath -ArgumentList '/S' -Wait -PassThru
Write-Output ('INSTALL_EXIT ' + $install.ExitCode)
if ($install.ExitCode -ne 0) {
  Restore-RollbackPoint ('installer_exit_' + $install.ExitCode)
  exit 4
}

$exe = Join-Path $product 'alex-llm.exe'
if (-not (Test-Path -LiteralPath $exe)) {
  Restore-RollbackPoint 'installed_binary_missing'
  exit 4
}
$exeHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $exe).Hash.ToLower()
Write-Output ('INSTALLED_EXE ' + $exeHash)
if ($desktopHash -and $exeHash -ne $desktopHash) {
  Restore-RollbackPoint 'installed_exe_hash_mismatch'
  exit 4
}

$health = Start-Product $exe
if (-not $health) {
  Restore-RollbackPoint 'no_health_after_upgrade'
  exit 5
}
Write-Output ('HEALTH version=' + $health.version)
if ("$($health.version)" -ne $ExpectVersion) {
  Restore-RollbackPoint ('health_version_' + $health.version)
  exit 5
}

$after = & $py (Join-Path $repo 'artifacts\acceptance-127\production-baseline.py') | ConvertFrom-Json
$report.after = $after
$report.health = $health
$mismatch = @()
foreach ($name in @($before.content.PSObject.Properties.Name)) {
  if ($after.content.$name.sha256 -ne $before.content.$name.sha256) { $mismatch += $name }
}
$preserved =
  $after.integrity -eq 'ok' -and
  $after.foreign_key_violations -eq 0 -and
  $after.alembic -eq $ExpectAlembic -and
  $mismatch.Count -eq 0
$report.data_preserved = $preserved
$report.content_mismatch = $mismatch
if (-not $preserved) {
  Restore-RollbackPoint ('data_not_preserved:' + ($mismatch -join ','))
  exit 6
}

$report.verdict = 'UPGRADED'
$report | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath $outPath -Encoding UTF8
$report | ConvertTo-Json -Depth 10
exit 0
