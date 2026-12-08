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
  # An explicit release manifest is the authority for what is being rolled out. The defaults below
  # exist only for an interactive check and are never used by the gated Apply.
  [string]$Manifest = '',
  [string]$Installer = 'apps\desktop\src-tauri\target\release\bundle\nsis\Canalla LLM_1.2.8_x64-setup.exe',
  [string]$ExpectSha256 = '',
  [string]$ExpectVersion = '1.2.8',
  [string]$ExpectAlembic = '0019',
  # The commit the binaries were built from. A report/evidence commit made later must not
  # invalidate an unchanged binary, and an actual code change must require a rebuild.
  [string]$ProductCommit = '',
  # The readiness stage this install is claiming. PRE_ROLLOUT_READY is the release default;
  # ENGINEERING_READY is an explicit candidate install whose LIVE matrix is not closed yet, and it
  # is recorded as such instead of silently treating the candidate as fully accepted.
  [string]$Target = 'PRE_ROLLOUT_READY',
  [string]$OutFile = 'artifacts\acceptance-127\rollout-check.json',
  # Isolation for a native staging rehearsal. Empty means the real product/data paths.
  [string]$ProductDir = '',
  [string]$DataDir = '',
  [string]$RollbackRoot = '',
  [switch]$RehearseRollback
)
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$manifestDoc = $null
if ($Manifest) {
  $manifestPathIn = if ([System.IO.Path]::IsPathRooted($Manifest)) { $Manifest } else { Join-Path $repo $Manifest }
  if (-not (Test-Path -LiteralPath $manifestPathIn)) { throw "release manifest not found: $manifestPathIn" }
  $manifestDoc = Get-Content -LiteralPath $manifestPathIn -Raw | ConvertFrom-Json
  if ($manifestDoc.installer.path) { $Installer = [string]$manifestDoc.installer.path }
  if ($manifestDoc.installer.sha256) { $ExpectSha256 = [string]$manifestDoc.installer.sha256 }
  if ($manifestDoc.version) { $ExpectVersion = [string]$manifestDoc.version }
  if ($manifestDoc.alembic_head) { $ExpectAlembic = [string]$manifestDoc.alembic_head }
  if ($manifestDoc.product_commit) { $ProductCommit = [string]$manifestDoc.product_commit }
}
$product = if ($ProductDir) { $ProductDir } else { Join-Path $env:LOCALAPPDATA 'Programs\Canalla LLM' }
$data = if ($DataDir) { $DataDir } else { Join-Path $env:LOCALAPPDATA 'Alex LLM' }
$db = Join-Path $data 'data\alex.db'
$rollbackRoot = if ($RollbackRoot) { $RollbackRoot } else { Join-Path $data 'rollback-point' }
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

function New-RollbackPoint {
  # A verified point that describes the state *immediately before* this upgrade: the real program
  # tree, a WAL-consistent database snapshot, the user's own document/task files and a manifest
  # with hashes. If it cannot be created and verified, the upgrade is refused.
  $stamp = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ')
  $point = Join-Path $rollbackRoot $stamp
  $programCopy = Join-Path $point 'program'
  $snap = Join-Path $point 'data\alex.db'
  New-Item -ItemType Directory -Force -Path $point, (Split-Path -Parent $snap) | Out-Null
  if (Test-Path -LiteralPath $product) {
    Copy-Item -LiteralPath $product -Destination $programCopy -Recurse -Force
  }
  $snapshotInfo = & $py (Join-Path $repo 'artifacts\acceptance-127\snapshot_db.py') $db $snap 2>&1 | Out-String
  if ($LASTEXITCODE -ne 0) { throw ('snapshot_failed: ' + $snapshotInfo.Trim()) }
  $info = $snapshotInfo | ConvertFrom-Json
  if ($info.integrity -ne 'ok') { throw ('snapshot_not_verified: ' + $info.integrity) }
  # The user's own files that the database rows point at. Never secrets, identity or the GGUF.
  foreach ($name in @('documents', 'tasks')) {
    $sourceDir = Join-Path $data $name
    if (Test-Path -LiteralPath $sourceDir) {
      Copy-Item -LiteralPath $sourceDir -Destination (Join-Path $point $name) -Recurse -Force
    }
  }
  $journal = Join-Path $data 'host-journal.json'
  if (Test-Path -LiteralPath $journal) {
    Copy-Item -LiteralPath $journal -Destination $point -Force
  }
  $exe = Join-Path $programCopy 'alex-llm.exe'
  if (-not (Test-Path -LiteralPath $exe)) { throw 'rollback_program_missing' }
  $exeHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $exe).Hash.ToLower()
  $manifest = [ordered]@{
    kind = 'local rollback point'
    created_at = $stamp
    verified = $true
    contains_secrets = $false
    contains_identity = $false
    snapshot = [ordered]@{
      path = $snap
      bytes = $info.bytes
      sha256 = $info.sha256
      integrity = $info.integrity
      counts = $info.counts
      alembic = $info.alembic
    }
    program = [ordered]@{
      path = $programCopy
      version = ([string](Get-Item -LiteralPath $exe).VersionInfo.ProductVersion).Trim()
      exe_sha256 = $exeHash
    }
  }
  $manifestPathOut = Join-Path $point 'manifest.json'
  $manifest | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $manifestPathOut -Encoding UTF8
  # Verify what was written, not what we intended to write.
  $written = Get-Content -LiteralPath $manifestPathOut -Raw | ConvertFrom-Json
  $snapshotHash = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $point 'data\alex.db')).Hash.ToLower()
  if ($snapshotHash -ne $written.snapshot.sha256) { throw 'rollback_snapshot_hash_mismatch' }
  return [pscustomobject]@{ Path = $point; Manifest = $manifestPathOut; Snapshot = $snap; Sha256 = $snapshotHash }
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
      expected_program_sha256 = if ($m) { $m.program.exe_sha256 } else { '' }
      expected_db_sha256 = if ($m) { $m.snapshot.sha256 } else { '' }
    }
    $restored = $programRestored -and $dbRestored
    if ($m) {
      $restored = $restored -and
        ($programHash -eq ([string]$m.program.exe_sha256)) -and
        ($dbHash -eq ([string]$m.snapshot.sha256))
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
  Add-Check 'installer.sha256' ($ExpectSha256 -and $sha -eq $ExpectSha256) $sha
  Add-Check 'installer.version_in_name' ($ExpectVersion -and ([System.IO.Path]::GetFileName($installerPath) -like "*$ExpectVersion*")) $installerPath
} else {
  Add-Check 'installer.exists' $false $installerPath
}

# --- the rollback point ------------------------------------------------------------------------
# Not "the newest manifest by file mtime": the point must describe the currently installed version
# and its snapshot must still hash to what the manifest claims. A stale or half-written directory
# is never silently chosen.
$installedExe = Join-Path $product 'alex-llm.exe'
$installedVersion = if (Test-Path -LiteralPath $installedExe) { ([string](Get-Item -LiteralPath $installedExe).VersionInfo.ProductVersion).Trim() } else { '' }
$manifestPath = $null
$manifest = $null
$chosen = $null
$candidates = @()
foreach ($file in (Get-ChildItem -LiteralPath $rollbackRoot -Directory -ErrorAction SilentlyContinue | ForEach-Object { Get-Item -LiteralPath (Join-Path $_.FullName 'manifest.json') -ErrorAction SilentlyContinue })) {
  try { $candidate = Get-Content -LiteralPath $file.FullName -Raw | ConvertFrom-Json } catch { continue }
  # Only our own point manifests. The copied WebView2 profile contains Chromium component
  # manifests that happen to share the name and would otherwise break the scan.
  if (-not $candidate.program.path -or -not $candidate.snapshot.path) { continue }
  $snapshot = [string]$candidate.snapshot.path
  $snapshotHash = if ($snapshot -and (Test-Path -LiteralPath $snapshot)) { (Get-FileHash -Algorithm SHA256 -LiteralPath $snapshot).Hash.ToLower() } else { '' }
  $version = [string]$candidate.program.version
  $programRoot = [string]$candidate.program.path
  $programExe = if ($programRoot) { Join-Path $programRoot 'alex-llm.exe' } else { '' }
  $programHash = if ($programExe -and (Test-Path -LiteralPath $programExe)) { (Get-FileHash -Algorithm SHA256 -LiteralPath $programExe).Hash.ToLower() } else { '' }
  $candidates += [pscustomobject]@{
    File = $file
    Manifest = $candidate
    SnapshotHash = $snapshotHash
    Version = $version
    ProgramHash = $programHash
    SnapshotOk = ([bool]$snapshot -and $snapshotHash -eq ([string]$candidate.snapshot.sha256))
    ProgramOk = ([bool]$programHash -and $programHash -eq ([string]$candidate.program.exe_sha256))
    VersionOk = ($installedVersion -and $version -eq $installedVersion)
  }
}
$chosen = $candidates | Where-Object { $_.SnapshotOk -and $_.ProgramOk -and $_.VersionOk } |
  Sort-Object { [string]$_.Manifest.created_at } -Descending | Select-Object -First 1
if (-not $chosen) {
  # After a failed (or partially completed) upgrade the installed version no longer matches any
  # point. The newest point whose snapshot and program still verify is the honest recovery target;
  # the version difference is recorded rather than hidden.
  $chosen = $candidates | Where-Object { $_.SnapshotOk -and $_.ProgramOk } |
    Sort-Object { [string]$_.Manifest.created_at } -Descending | Select-Object -First 1
}
if ($chosen) {
  $manifestPath = $chosen.File
  $manifest = $chosen.Manifest
  Add-Check 'rollback.point' ($chosen.SnapshotOk -and $chosen.ProgramOk) ("{0} version {1} snapshot {2}" -f $manifestPath.Directory.Name, $chosen.Version, $chosen.SnapshotHash)
  if (-not ($Apply -or $Check)) {
    Add-Check 'rollback.version_match' $chosen.VersionOk ("installed {0}; rollback {1}" -f $installedVersion, $chosen.Version)
  }
  $programRoot = [string]$chosen.Manifest.program.path
  Add-Check 'rollback.program_path' ([bool]$programRoot) $programRoot
  if ($programRoot) {
    $programExe = Join-Path $programRoot 'alex-llm.exe'
    $header = if (Test-Path -LiteralPath $programExe) { [System.IO.File]::ReadAllBytes($programExe)[0..1] } else { @() }
    Add-Check 'rollback.program_is_exe' (($header.Length -eq 2) -and ($header[0] -eq 0x4D) -and ($header[1] -eq 0x5A)) $programExe
  }
} else {
  if ($Apply -or $Check) {
    # The point that matters is created from the quiescent product immediately before the
    # installer runs. A preflight reports that it will be created; no previous point is required
    # for the first 1.2.8 upgrade.
    Add-Check 'rollback.point' $true 'none yet; a verified point is created before Apply'
  } else {
    Add-Check 'rollback.point' $false ("no verified manifest for installed version {0} under {1}" -f $installedVersion, $rollbackRoot)
  }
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
  '--repo', $repo, '--out', $gateOut,
  '--installer', $installerPath
)
if ($ProductCommit) { $gateArgs += @('--product-commit', $ProductCommit) }
$gateArgs += @('--target', $Target)
$report.target_stage = $Target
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

# The point is created from the stopped, quiescent product: a consistent SQLite snapshot (WAL
# included) and the real program tree. No verified point means no upgrade.
try {
  $point = New-RollbackPoint
  $report.rollback_point = [ordered]@{
    path = $point.Path
    manifest = $point.Manifest
    snapshot_sha256 = $point.Sha256
  }
  # A failure from here on restores this freshly verified point, not an older one.
  $manifestPath = Get-Item -LiteralPath $point.Manifest
  $manifest = Get-Content -LiteralPath $point.Manifest -Raw | ConvertFrom-Json
} catch {
  Write-Output ('ROLLOUT_REFUSED: ' + $_.Exception.Message)
  $report.verdict = 'BLOCKED'
  $report | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath $outPath -Encoding UTF8
  exit 7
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
$report.installed_exe_hash = $exeHash
$report.expected_desktop_hash = $desktopHash

# Identity is not "the same size and a small number of differences in the last megabyte". The
# verifier reads both files completely, parses the PE headers, hashes every section and requires
# every differing byte to be a declared, verified bundler substitution. An unexplained byte in
# .text, .data, .rdata or the headers refuses the upgrade.
$identityScript = Join-Path $repo 'artifacts\acceptance-127\live\verify_exe_identity.py'
$referenceExe = Join-Path $repo 'apps\desktop\src-tauri\target\release\alex-llm.exe'
$identityOut = Join-Path $repo 'artifacts\acceptance-127\installed-identity.json'
$identityArgs = @($identityScript, '--reference', $referenceExe, '--installed', $exe, '--out', $identityOut)
if ($desktopHash) { $identityArgs += @('--expected-reference-sha256', [string]$desktopHash) }
if ($manifestDoc -and $manifestDoc.desktop.expected_installed_sha256) {
  $identityArgs += @('--expected-installed-sha256', [string]$manifestDoc.desktop.expected_installed_sha256)
}
if ($manifestDoc -and $manifestDoc.desktop.bundler_substitutions) {
  foreach ($substitution in $manifestDoc.desktop.bundler_substitutions) {
    $identityArgs += @(
      '--substitution',
      ('{0}:{1}:{2}' -f $substitution.offset, $substitution.before_hex, $substitution.after_hex)
    )
  }
}
$installedSidecar = Join-Path $product 'sidecar\alex-backend\alex-backend.exe'
if (Test-Path -LiteralPath $installedSidecar) {
  $identityArgs += @('--sidecar', $installedSidecar)
  if ($manifestDoc -and $manifestDoc.sidecar.sha256) {
    $identityArgs += @('--expected-sidecar-sha256', [string]$manifestDoc.sidecar.sha256)
  }
}
if (-not (Test-Path -LiteralPath $referenceExe)) {
  Restore-RollbackPoint 'compiled_reference_missing'
  exit 4
}
& $py @identityArgs | Out-Null
$identityExit = $LASTEXITCODE
$identity = if (Test-Path -LiteralPath $identityOut) {
  Get-Content -LiteralPath $identityOut -Raw | ConvertFrom-Json
} else { $null }
$report.installed_identity = $identity
if ($identityExit -ne 0 -or -not $identity -or -not $identity.ok) {
  Restore-RollbackPoint 'installed_exe_identity_unproven'
  exit 4
}
Add-Check 'installed.identity' $true (
  'method ' + $identity.method + '; ' + $identity.diff_count + ' declared byte(s) at ' +
  (($identity.differing_offsets | ForEach-Object { $_ }) -join ',')
)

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
