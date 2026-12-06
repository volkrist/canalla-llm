# Post-release restart check on the installed 1.2.7.
$ErrorActionPreference = 'Continue'
$product = Join-Path $env:LOCALAPPDATA 'Programs\Canalla LLM'
$exe = Join-Path $product 'alex-llm.exe'

$app = Get-Process alex-llm -ErrorAction SilentlyContinue
if ($app) { $app.CloseMainWindow() | Out-Null }
Start-Sleep -Seconds 8
$left = Get-Process alex-llm,alex-backend -ErrorAction SilentlyContinue
if ($left) {
  foreach ($process in $left) { try { Stop-Process -Id $process.Id -Force } catch { } }
  Start-Sleep -Seconds 3
}
$listener = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue
if ($listener) { 'PORT8000_STILL_LISTENING pid=' + $listener.OwningProcess } else { 'PORT8000_FREE' }

Start-Process -FilePath $exe -WorkingDirectory $product | Out-Null
$health = $null
$deadline = (Get-Date).AddSeconds(180)
while ((Get-Date) -lt $deadline) {
  try { $health = Invoke-RestMethod -Uri 'http://127.0.0.1:8000/health' -TimeoutSec 3; break } catch { Start-Sleep -Seconds 2 }
}
if (-not $health) { 'RESTART_FAILED no health'; exit 1 }
$window = Get-Process alex-llm -ErrorAction SilentlyContinue | Select-Object -First 1
'HEALTH version={0} instance={1}' -f $health.version, $health.instance
'WINDOW title={0}' -f $window.MainWindowTitle
exit 0
