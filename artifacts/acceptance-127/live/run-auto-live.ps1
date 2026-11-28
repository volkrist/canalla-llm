param([double]$Minutes = 180)
$ErrorActionPreference = 'Stop'
$dir = $PSScriptRoot
$py = 'C:\Users\Volkr\Documents\Codex\2026-09-13\x20\outputs\worktrees\alex-llm\ozone-daisy\alex-llm\apps\backend\.venv\Scripts\python.exe'
# One executor only: a stray gate loop would race the manifest and the staging window.
Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" |
  Where-Object { $_.CommandLine -match 'auto_live\.py' } |
  ForEach-Object { try { Stop-Process -Id $_.ProcessId -Force; "cleaned $($_.ProcessId)" } catch { } }
Start-Sleep -Seconds 1
$runner = Start-Process -FilePath $py `
  -ArgumentList @('-u', (Join-Path $dir 'auto_live.py'), '--minutes', "$Minutes") `
  -WorkingDirectory $dir `
  -RedirectStandardOutput (Join-Path $dir 'auto-live-run.log') `
  -RedirectStandardError (Join-Path $dir 'auto-live-run.err.log') `
  -WindowStyle Hidden -PassThru
"auto_live_pid=$($runner.Id)"
