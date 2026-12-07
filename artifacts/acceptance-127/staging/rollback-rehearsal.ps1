# Native (not VM) rollback rehearsal with real binaries.
#
# The previous version of this rehearsal used two text files named `alex-llm.exe`. That proves a
# file copy, not a rollback: a product binary is a PE image, and the restored program must be one.
#
# This rehearsal:
#   * copies the real installed 1.2.7 program tree (real `alex-llm.exe`, host loop, sidecar) into an
#     isolated rollback point under %TEMP%;
#   * builds a real SQLite database and a mutated one;
#   * damages the isolated product (real EXE with a changed byte, plus a marker);
#   * runs the real rollout script's restore path;
#   * proves the restored EXE hash, the PE header, the restored database content and that the marker
#     is gone;
#   * launches the *restored* sidecar on an isolated port and data root, and reads its own
#     `/health` version — the restored artifact must actually answer.
#
# Production install, production data root and port 8000 are never touched.
param()
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..')).Path
$py = Join-Path $repo 'apps\backend\.venv\Scripts\python.exe'
$stage = Join-Path $env:TEMP 'canalla-rollback-rehearsal'
if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
$product = Join-Path $stage 'Programs\Canalla LLM'
$data = Join-Path $stage 'data-root'
$rollbackRoot = Join-Path $stage 'rollback'
$stamp = '20261207T000000Z'
$goodProgram = Join-Path $rollbackRoot "$stamp\program"
$goodData = Join-Path $rollbackRoot "$stamp\data"
$db = Join-Path $data 'data\alex.db'
New-Item -ItemType Directory -Force -Path $product, (Join-Path $data 'data'), $goodProgram, $goodData | Out-Null

# --- the previous, good program: the real installed 1.2.7 tree --------------------------------
$sourceProduct = Join-Path $env:LOCALAPPDATA 'Programs\Canalla LLM'
if (-not (Test-Path -LiteralPath (Join-Path $sourceProduct 'alex-llm.exe'))) {
  throw "no installed product to copy from: $sourceProduct"
}
Copy-Item -LiteralPath (Join-Path $sourceProduct 'alex-llm.exe') -Destination $goodProgram -Force
if (Test-Path -LiteralPath (Join-Path $sourceProduct 'alex-host-loop.exe')) {
  Copy-Item -LiteralPath (Join-Path $sourceProduct 'alex-host-loop.exe') -Destination $goodProgram -Force
}
$sourceSidecar = Join-Path $sourceProduct 'sidecar'
if (Test-Path -LiteralPath $sourceSidecar) {
  Copy-Item -LiteralPath $sourceSidecar -Destination (Join-Path $goodProgram 'sidecar') -Recurse -Force
}
# A real-schema database is required: the restored sidecar legitimately refuses to migrate a
# database whose pre-upgrade backup cannot be verified. This is a WAL-consistent copy of the
# installed database, with its own marker table added in the copy only.
$sourceDb = Join-Path $env:LOCALAPPDATA 'Alex LLM\data\alex.db'
if (-not (Test-Path -LiteralPath $sourceDb)) { throw "no installed database to snapshot: $sourceDb" }
& $py (Join-Path $PSScriptRoot 'rollback_rehearsal_db.py') snapshot $sourceDb (Join-Path $goodData 'alex.db')
& $py (Join-Path $PSScriptRoot 'rollback_rehearsal_db.py') mark (Join-Path $goodData 'alex.db') 'ORIGINAL-DATA'

# --- the broken state: a real EXE with a changed byte, and a modified database -----------------
$brokenExe = Join-Path $product 'alex-llm.exe'
Copy-Item -LiteralPath (Join-Path $goodProgram 'alex-llm.exe') -Destination $brokenExe -Force
$bytes = [System.IO.File]::ReadAllBytes($brokenExe)
$bytes[$bytes.Length - 1] = $bytes[$bytes.Length - 1] -bxor 0x01
[System.IO.File]::WriteAllBytes($brokenExe, $bytes)
Set-Content -LiteralPath (Join-Path $product 'half_upgrade.marker') -Value 'broken' -Encoding UTF8
& $py (Join-Path $PSScriptRoot 'rollback_rehearsal_db.py') snapshot (Join-Path $goodData 'alex.db') $db
& $py (Join-Path $PSScriptRoot 'rollback_rehearsal_db.py') mark $db 'MUTATED-DATA'

$programHash = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $goodProgram 'alex-llm.exe')).Hash.ToLower()
$dbHash = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $goodData 'alex.db')).Hash.ToLower()
$manifest = [ordered]@{
  kind = 'local rollback point'
  created_at = $stamp
  verified = $true
  snapshot = [ordered]@{
    path = (Join-Path $goodData 'alex.db')
    bytes = (Get-Item -LiteralPath (Join-Path $goodData 'alex.db')).Length
    sha256 = $dbHash
  }
  program = [ordered]@{
    path = $goodProgram
    version = ([string](Get-Item -LiteralPath (Join-Path $goodProgram 'alex-llm.exe')).VersionInfo.ProductVersion).Trim()
    exe_sha256 = $programHash
  }
  contains_secrets = $false
}
$manifest | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $rollbackRoot "$stamp\manifest.json") -Encoding UTF8

$out = Join-Path $stage 'rehearsal.json'
& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $repo 'artifacts\acceptance-127\rollout-1.2.7.ps1') `
  -RehearseRollback `
  -ProductDir $product `
  -DataDir $data `
  -RollbackRoot $rollbackRoot `
  -OutFile $out | Out-Null

$report = Get-Content -LiteralPath $out -Raw | ConvertFrom-Json
$restoredPath = Join-Path $product 'alex-llm.exe'
$restoredExe = (Get-FileHash -Algorithm SHA256 -LiteralPath $restoredPath).Hash.ToLower()
$restoredHeader = [System.IO.File]::ReadAllBytes($restoredPath)[0..1]
$restoredValue = & $py (Join-Path $PSScriptRoot 'rollback_rehearsal_db.py') read $db
$markerGone = -not (Test-Path -LiteralPath (Join-Path $product 'half_upgrade.marker'))

# --- the restored artifact must answer ---------------------------------------------------------
$health = $null
$sidecar = Join-Path $product 'sidecar\alex-backend\alex-backend.exe'
$restoredVersion = ([string](Get-Item -LiteralPath $restoredPath).VersionInfo.ProductVersion).Trim()
if (Test-Path -LiteralPath $sidecar) {
  $env:ALEX_LLM_DATA_DIR = $data
  $env:ALEX_BACKEND_PORT = '8123'
  $env:ALEX_BACKEND_HOST = '127.0.0.1'
  $env:ALEX_PACKAGED = '1'
  $env:LLM_PROVIDER = 'mock'
  $env:ALEX_AI_MODE = 'direct'
  $proc = Start-Process -FilePath $sidecar -PassThru -WindowStyle Hidden
  $deadline = (Get-Date).AddSeconds(120)
  while ((Get-Date) -lt $deadline) {
    try {
      $health = Invoke-RestMethod -Uri 'http://127.0.0.1:8123/health' -TimeoutSec 3
      break
    } catch { Start-Sleep -Seconds 2 }
  }
  try { Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue } catch { }
  Start-Sleep -Seconds 2
  Remove-Item Env:ALEX_LLM_DATA_DIR, Env:ALEX_BACKEND_PORT, Env:ALEX_BACKEND_HOST, Env:ALEX_PACKAGED, Env:LLM_PROVIDER, Env:ALEX_AI_MODE -ErrorAction SilentlyContinue
}

$ok = (
  $report.verdict -eq 'ROLLBACK_REHEARSED' -and
  $restoredExe -eq $programHash -and
  $restoredHeader[0] -eq 0x4D -and $restoredHeader[1] -eq 0x5A -and
  $restoredValue -eq 'ORIGINAL-DATA' -and
  $markerGone -and
  $health -and ([string]$health.version).Trim() -eq $restoredVersion
)
$result = [ordered]@{
  ok = $ok
  verdict = $report.verdict
  restored_exe_matches = ($restoredExe -eq $programHash)
  restored_exe_is_pe = ($restoredHeader[0] -eq 0x4D -and $restoredHeader[1] -eq 0x5A)
  restored_exe_version = $restoredVersion
  restored_db_value = $restoredValue
  half_upgrade_marker_removed = $markerGone
  restored_health_version = if ($health) { [string]$health.version } else { '' }
  real_binaries = $true
  report = $report
  at = (Get-Date).ToString('o')
}
$result | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath (Join-Path $PSScriptRoot 'rollback-rehearsal.json') -Encoding UTF8
$result | ConvertTo-Json -Depth 10
# The staging tree holds a copy of the owner's database; it must not be left behind.
Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
if (-not $ok) { exit 1 }
exit 0
