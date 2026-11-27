$ErrorActionPreference = 'Continue'
$d = Join-Path $env:LOCALAPPDATA 'Alex LLM'
$o = @()
$o += "ROOT " + $d
foreach ($name in @('logs\supervisor.jsonl', 'logs\backend.log')) {
  $x = Join-Path $d $name
  if (Test-Path $x) {
    $item = Get-Item $x
    $o += '### ' + $item.FullName + ' (' + $item.Length + ' bytes, ' + $item.LastWriteTime + ')'
    $o += (Get-Content $x -Tail 300 -ErrorAction SilentlyContinue)
  } else {
    $o += '### MISSING ' + $x
  }
}
$o += '### END'
Invoke-WebRequest -Uri 'http://10.0.2.2:8765/log' -Method Post -Body ($o -join [char]10) -ContentType 'text/plain' -UseBasicParsing -TimeoutSec 30 | Out-Null
