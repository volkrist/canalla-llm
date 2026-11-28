# Put the freshly built desktop into the isolated staging tree and start it with the device host.
param([switch]$Live)
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $PSScriptRoot))
$stage = Join-Path $env:TEMP 'canalla-127-stage'
$source = Join-Path $repo 'apps\desktop\src-tauri\target\release\alex-llm.exe'

& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'stop-all.ps1') | Out-Null
Copy-Item -LiteralPath $source -Destination (Join-Path $stage 'alex-llm.exe') -Force
$hash = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $stage 'alex-llm.exe')).Hash.ToLower()
"STAGED alex-llm.exe sha256=$hash"

if ($Live) {
  & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'launch-stage.ps1') -Live
} else {
  & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'launch-stage.ps1')
}

$deadline = (Get-Date).AddSeconds(120)
$health = $null
while ((Get-Date) -lt $deadline) {
  try { $health = Invoke-RestMethod -Uri 'http://127.0.0.1:8000/health' -TimeoutSec 3; break } catch { Start-Sleep -Seconds 1 }
}
if (-not $health) { throw 'STAGING_UNHEALTHY' }
'HEALTH version={0} instance={1}' -f $health.version, $health.instance

# No separate host loop here on purpose: the staged window's own Computer service is the device's
# executor. A second alex-host-loop.exe on the same device credential claims the same job twice,
# and the second claim correctly reports host_result_unknown. One device, one executor.
