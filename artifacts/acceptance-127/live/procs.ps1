Get-CimInstance Win32_Process |
  Where-Object { $_.Name -match 'python|alex-backend|alex-llm' } |
  Select-Object ProcessId, Name, ParentProcessId, CommandLine |
  Format-List
