$ports = 18081, 8000, 9243
foreach ($port in $ports) {
  $listener = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
  if ($listener) { 'PORT {0} LISTENING pid={1}' -f $port, ($listener | Select-Object -First 1).OwningProcess }
  else { 'PORT {0} FREE' -f $port }
}
$stray = Get-CimInstance Win32_Process | Where-Object {
  $_.CommandLine -and ($_.CommandLine -match 'fake_model\.py|app\.runtime_entry|auto_live\.py|level7_gui\.py')
}
if ($stray) { $stray | ForEach-Object { 'STRAY pid={0} {1}' -f $_.ProcessId, $_.Name } } else { 'NO_STRAY_HARNESS' }
