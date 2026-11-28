$hostProc = Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'alex-host-loop.exe' }
if ($hostProc) {
  foreach ($p in $hostProc) { 'HOST pid={0} ppid={1} created={2}' -f $p.ProcessId, $p.ParentProcessId, $p.CreationDate }
} else { 'HOST_NOT_RUNNING' }
$stage = Join-Path $env:TEMP 'canalla-127-stage'
foreach ($name in @('e2e-host.out.log', 'e2e-host.err.log')) {
  $path = Join-Path $stage "logs\$name"
  if (Test-Path -LiteralPath $path) {
    "--- $name ---"
    Get-Content -LiteralPath $path -Tail 15
  }
}
