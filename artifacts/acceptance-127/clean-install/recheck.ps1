# Re-install the exact artifact in the VM and report the packaged binary's size and hash.
$ErrorActionPreference = 'Continue'
$base = 'http://10.0.2.2:8765'
$setup = Join-Path $env:TEMP 'Canalla-127-setup.exe'
$install = Join-Path $env:LOCALAPPDATA 'Programs\Canalla LLM'
$lines = New-Object System.Collections.Generic.List[string]

function Say($t) {
  $lines.Add([string]$t)
  Write-Host $t
  try { Invoke-WebRequest -Uri "$base/recheck-log" -Method Post -Body ($lines -join "`r`n") -ContentType 'text/plain' -UseBasicParsing -TimeoutSec 10 | Out-Null } catch { }
}

Say "SETUP_BYTES $((Get-Item $setup).Length)"
Say "SETUP_SHA256 $((Get-FileHash $setup -Algorithm SHA256).Hash.ToLower())"
$p = Start-Process -FilePath $setup -ArgumentList '/S' -Wait -PassThru
Say "INSTALL_EXIT $($p.ExitCode)"
Start-Sleep -Seconds 8
foreach ($name in 'alex-llm.exe', 'Canalla LLM.exe', 'uninstall.exe') {
  $f = Join-Path $install $name
  if (Test-Path $f) {
    Say ("FILE {0} size={1} sha256={2} version={3}" -f $name, (Get-Item $f).Length, (Get-FileHash $f -Algorithm SHA256).Hash.ToLower(), (Get-Item $f).VersionInfo.ProductVersion)
  }
}
$side = Join-Path $install 'sidecar\alex-backend\alex-backend.exe'
if (Test-Path $side) {
  Say ("FILE sidecar size={0} sha256={1} version={2}" -f (Get-Item $side).Length, (Get-FileHash $side -Algorithm SHA256).Hash.ToLower(), (Get-Item $side).VersionInfo.ProductVersion)
}
Get-ChildItem $install -Recurse -File -ErrorAction SilentlyContinue |
  Where-Object { $_.Extension -in '.exe', '.dll' } |
  ForEach-Object { Say ("LIST {0} size={1}" -f $_.FullName.Replace($install, ''), $_.Length) }
Say 'DONE'
