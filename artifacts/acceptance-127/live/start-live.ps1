# Start the paid acceptance runner and bind the watchdog to its real PID.
#
# The watchdog terminates any Pod whose runner PID is gone, so a hand-typed PID is dangerous: one
# stale number kills a paying Pod within one poll (it happened on 26 Nov 2026). This wrapper reads
# the PID from the process object instead of a human copying it.
param(
  [string]$Script = 'level7_gui.py',
  [double]$Minutes = 100
)
$ErrorActionPreference = 'Stop'
$dir = $PSScriptRoot
$base = [System.IO.Path]::GetFileNameWithoutExtension($Script)
$py = 'C:\Users\Volkr\Documents\Codex\2026-09-13\x20\outputs\worktrees\alex-llm\ozone-daisy\alex-llm\apps\backend\.venv\Scripts\python.exe'

# One runner at a time. Two harnesses used to overlap (one adopted another's task), so a stray
# process from an earlier attempt is stopped before anything new starts.
Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" |
  Where-Object { $_.CommandLine -match 'level7_gui\.py|capabilities_gui\.py|wait_then_run\.py' } |
  ForEach-Object { try { Stop-Process -Id $_.ProcessId -Force; "cleaned stray $($_.ProcessId)" } catch { } }
Start-Sleep -Seconds 1

$runner = Start-Process -FilePath $py `
  -ArgumentList @('-u', (Join-Path $dir $Script)) `
  -WorkingDirectory $dir `
  -RedirectStandardOutput (Join-Path $dir "$base-run.log") `
  -RedirectStandardError (Join-Path $dir "$base-run.err.log") `
  -WindowStyle Hidden -PassThru

Start-Sleep -Seconds 3
$watchdog = Start-Process -FilePath $py `
  -ArgumentList @('-u', (Join-Path $dir 'watchdog_arm.py'), '--max-minutes', "$Minutes",
                  '--runner-pid', "$($runner.Id)", '--discover-seconds', '4200') `
  -WorkingDirectory $dir `
  -RedirectStandardOutput (Join-Path $dir 'watchdog-run.log') `
  -RedirectStandardError (Join-Path $dir 'watchdog-run.err.log') `
  -WindowStyle Hidden -PassThru

"runner_pid=$($runner.Id) watchdog_pid=$($watchdog.Id)"
