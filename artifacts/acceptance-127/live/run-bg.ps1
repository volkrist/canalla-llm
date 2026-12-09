# Start a long-running PowerShell script fully detached from the caller's console.
param(
  [Parameter(Mandatory = $true)][string]$Script,
  [Parameter(Mandatory = $true)][string]$Out
)
$ErrorActionPreference = 'Stop'
$process = Start-Process -FilePath 'powershell.exe' `
  -ArgumentList @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $Script) `
  -RedirectStandardOutput $Out -RedirectStandardError "$Out.err" `
  -WindowStyle Hidden -PassThru
"started=$($process.Id)" | Out-File -FilePath "$Out.pid" -Encoding utf8
