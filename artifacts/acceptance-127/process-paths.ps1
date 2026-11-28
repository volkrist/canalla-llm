# Read-only: process paths and the owner of port 8000, so staging is never confused with production.
$rows = Get-CimInstance Win32_Process |
  Where-Object { $_.Name -in @('alex-llm.exe', 'alex-backend.exe', 'alex-host-loop.exe', 'python.exe') }
foreach ($row in $rows) {
  $line = '{0} pid={1} ppid={2} path={3}' -f $row.Name, $row.ProcessId, $row.ParentProcessId, $row.ExecutablePath
  if ($row.Name -eq 'python.exe') {
    $cmd = $row.CommandLine
    if ($cmd -match 'runtime_entry|alex') { $line += (' cmd=' + $cmd.Substring(0, [Math]::Min(180, $cmd.Length))) } else { continue }
  }
  $line
}
$listener = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue
if ($listener) {
  $pid8000 = ($listener | Select-Object -First 1).OwningProcess
  $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$pid8000"
  'PORT8000 pid={0} name={1} path={2}' -f $pid8000, $proc.Name, $proc.ExecutablePath
} else { 'PORT8000_LISTENING False' }
