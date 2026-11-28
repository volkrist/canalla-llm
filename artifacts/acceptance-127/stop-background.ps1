# Stop the free-work background helpers: the capacity/gate loop and the isolated staging window.
$ErrorActionPreference = 'Continue'
Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" |
  Where-Object { $_.CommandLine -match 'auto_live\.py|wait_capacity\.py' } |
  ForEach-Object { try { Stop-Process -Id $_.ProcessId -Force; "stopped watcher $($_.ProcessId)" } catch { } }
& 'C:\Users\Volkr\Documents\Codex\2026-09-13\x20\outputs\worktrees\alex-llm\ozone-daisy\alex-llm\artifacts\acceptance-127\staging\launch-stage.ps1' -Stop
Start-Sleep -Seconds 2
$left = @(Get-Process -Name 'alex-llm', 'alex-backend', 'alex-host-loop', 'tor' -ErrorAction SilentlyContinue)
"LEFTOVER_ALEX_PROCESSES $($left.Count)"
