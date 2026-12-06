# Native (not VM) rollback rehearsal.
#
# Creates an isolated fake product + data root + rollback point under %TEMP%, damages the product and
# the database, then runs the real rollout script's restore path against those directories. The
# production install and the production database are never touched.
param()
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..')).Path
$py = Join-Path $repo 'apps\backend\.venv\Scripts\python.exe'
$stage = Join-Path $env:TEMP 'canalla-rollback-rehearsal'
if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
$product = Join-Path $stage 'Programs\Canalla LLM'
$data = Join-Path $stage 'data-root'
$rollbackRoot = Join-Path $stage 'rollback'
$stamp = '20261206T000000Z'
$goodProgram = Join-Path $rollbackRoot "$stamp\program"
$goodData = Join-Path $rollbackRoot "$stamp\data"
$db = Join-Path $data 'data\alex.db'
New-Item -ItemType Directory -Force -Path $product, (Join-Path $data 'data'), $goodProgram, $goodData | Out-Null

# The previous, good program copy.
Set-Content -LiteralPath (Join-Path $goodProgram 'alex-llm.exe') -Value 'GOOD-1.2.7-PROGRAM' -Encoding UTF8
Set-Content -LiteralPath (Join-Path $goodProgram 'sidecar.txt') -Value 'good-sidecar' -Encoding UTF8
& $py (Join-Path $PSScriptRoot 'rollback_rehearsal_db.py') create (Join-Path $goodData 'alex.db') 'ORIGINAL-DATA'

# The broken state: a half-upgraded program and a modified database.
Set-Content -LiteralPath (Join-Path $product 'alex-llm.exe') -Value 'BROKEN-NEW-PROGRAM' -Encoding UTF8
Set-Content -LiteralPath (Join-Path $product 'half_upgrade.marker') -Value 'broken' -Encoding UTF8
& $py (Join-Path $PSScriptRoot 'rollback_rehearsal_db.py') create $db 'MUTATED-DATA'

$programHash = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $goodProgram 'alex-llm.exe')).Hash.ToLower()
$dbHash = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $goodData 'alex.db')).Hash.ToLower()
$manifest = [ordered]@{
  kind = 'local rollback point'
  created_at = $stamp
  snapshot = [ordered]@{
    path = (Join-Path $goodData 'alex.db')
    bytes = (Get-Item -LiteralPath (Join-Path $goodData 'alex.db')).Length
    sha256 = $dbHash
  }
  program = [ordered]@{
    path = $goodProgram
    version = '1.2.7'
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
$restoredExe = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $product 'alex-llm.exe')).Hash.ToLower()
$restoredValue = & $py (Join-Path $PSScriptRoot 'rollback_rehearsal_db.py') read $db
$markerGone = -not (Test-Path -LiteralPath (Join-Path $product 'half_upgrade.marker'))
$ok = (
  $report.verdict -eq 'ROLLBACK_REHEARSED' -and
  $restoredExe -eq $programHash -and
  $restoredValue -eq 'ORIGINAL-DATA' -and
  $markerGone
)
$result = [ordered]@{
  ok = $ok
  verdict = $report.verdict
  restored_exe_matches = ($restoredExe -eq $programHash)
  restored_db_value = $restoredValue
  half_upgrade_marker_removed = $markerGone
  report = $report
  at = (Get-Date).ToString('o')
}
$result | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath (Join-Path $PSScriptRoot 'rollback-rehearsal.json') -Encoding UTF8
$result | ConvertTo-Json -Depth 10
if (-not $ok) { exit 1 }
exit 0
