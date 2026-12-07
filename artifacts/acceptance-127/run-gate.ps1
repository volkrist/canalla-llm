# Full candidate release gate on one installer, with the log kept as evidence.
param(
  [string]$Commit = '2e1d166',
  [string]$Installer = 'apps\desktop\src-tauri\target\release\bundle\nsis\Canalla LLM_1.2.8_x64-setup.exe',
  [string]$Log = "artifacts\release-gate-1.2.8-$Commit.txt"
)
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$env:PATH = (Join-Path $env:USERPROFILE '.cargo\bin') + ';' + $env:PATH
Set-Location $repo
$python = (Resolve-Path (Join-Path $repo 'apps\backend\.venv\Scripts\python.exe')).Path
$env:ErrorActionPreference = 'Continue'
& $python scripts\release-gate.py candidate --installer $Installer --expect-commit $Commit --python $python *>&1 |
  Tee-Object -FilePath (Join-Path $repo $Log)
$code = $LASTEXITCODE
$env:ErrorActionPreference = 'Stop'
'GATE_EXIT {0} log {1}' -f $code, $Log
exit $code
