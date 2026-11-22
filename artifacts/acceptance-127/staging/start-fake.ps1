# Restart the staging inference server on its own port. Nothing else is touched.
$stage = Join-Path $env:TEMP 'canalla-127-stage'
$existing = Get-NetTCPConnection -LocalPort 18081 -State Listen -ErrorAction SilentlyContinue
if ($existing) {
  Stop-Process -Id $existing.OwningProcess -Force -ErrorAction SilentlyContinue
  Start-Sleep -Milliseconds 500
}
New-Item -ItemType Directory -Force -Path (Join-Path $stage 'fake'), (Join-Path $stage 'logs') | Out-Null
$python = (Resolve-Path 'apps\backend\.venv\Scripts\python.exe').Path
$script = (Resolve-Path 'artifacts\acceptance-127\staging\fake_model.py').Path
# `start /b` detaches the server from this shell; a redirect on Start-Process kept the console
# handle open and made the launcher wait for a process that never exits.
cmd /c "start `"canalla-fake`" /b `"$python`" `"$script`" 18081 `"$stage\fake`" `"$stage\workspace`" > `"$stage\logs\fake.out.log`" 2>&1"
Write-Output 'fake=restarted'
