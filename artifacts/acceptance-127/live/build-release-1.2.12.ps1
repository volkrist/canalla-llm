# Release artifact build for Canalla LLM 1.2.12 at the current HEAD.
# Sidecar first (its build stamp must match HEAD), then the signed NSIS installer.
$ErrorActionPreference = 'Stop'
$repo = (& git -C $PSScriptRoot rev-parse --show-toplevel).Trim()
Set-Location $repo
$cargoBin = Join-Path $env:USERPROFILE '.cargo\bin'
if (Test-Path $cargoBin) { $env:PATH = "$cargoBin;$env:PATH" }

$log = Join-Path $repo 'artifacts\acceptance-127\live\build-release-1.2.12.log'
"[build] repo=$repo" | Out-File -FilePath $log -Encoding utf8
"[build] HEAD = $(& git -C $repo rev-parse HEAD)" | Out-File -FilePath $log -Append -Encoding utf8

& (Join-Path $repo 'scripts\build-backend-sidecar.ps1') *>&1 | Tee-Object -FilePath $log -Append
if ($LASTEXITCODE -ne 0) { "[build] SIDECAR_FAILED $LASTEXITCODE" | Tee-Object -FilePath $log -Append; exit 1 }

& (Join-Path $repo 'scripts\production-signing.ps1') -Action Build `
  -KeyPath (Join-Path $env:USERPROFILE '.canalla-updater\production\canalla-updater-production.key') *>&1 |
  Tee-Object -FilePath $log -Append
$code = $LASTEXITCODE
"[build] INSTALLER_EXIT=$code" | Tee-Object -FilePath $log -Append
exit $code
