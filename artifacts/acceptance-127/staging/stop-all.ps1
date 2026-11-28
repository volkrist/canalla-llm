$ErrorActionPreference = 'Continue'
# Stop every staging process, including the dev backend (python -m app.runtime_entry), which the
# packaged name filter never matched. Production is packaged (alex-backend.exe), so this cannot
# touch it; the command-line filter is the extra guard.
Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" |
  Where-Object { $_.CommandLine -match 'app\.runtime_entry|auto_live\.py|wait_capacity\.py' } |
  ForEach-Object { try { Stop-Process -Id $_.ProcessId -Force; "stopped python $($_.ProcessId)" } catch { } }
Get-Process -Name 'alex-llm', 'alex-backend', 'alex-host-loop' -ErrorAction SilentlyContinue |
  ForEach-Object { try { Stop-Process -Id $_.Id -Force; "stopped $($_.ProcessName) $($_.Id)" } catch { } }
Start-Sleep -Seconds 3
"PORT8000_LISTENING $([bool](Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue))"
"LEFTOVER $((@(Get-Process -Name 'alex-llm', 'alex-backend', 'alex-host-loop' -ErrorAction SilentlyContinue)).Count)"
