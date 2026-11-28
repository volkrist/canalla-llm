# Read-only: which Canalla processes are running right now.
$names = @('alex-llm', 'alex-backend', 'alex-host-loop')
$rows = Get-Process -ErrorAction SilentlyContinue | Where-Object { $names -contains $_.ProcessName }
if (-not $rows) {
  'NO_CANALLA_PROCESSES'
} else {
  $rows | ForEach-Object { '{0} pid={1} start={2:o}' -f $_.ProcessName, $_.Id, $_.StartTime }
}
$listener = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue
if ($listener) { 'PORT8000_LISTENING pid={0}' -f ($listener | Select-Object -First 1).OwningProcess } else { 'PORT8000_LISTENING False' }
