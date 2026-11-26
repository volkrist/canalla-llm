$output = cmdkey /list 2>&1 | Out-String
$matches = [regex]::Matches($output, 'target=([^\s]+)')
$names = $matches | ForEach-Object { $_.Groups[1].Value } | Sort-Object -Unique
$names | Where-Object { $_ -match 'updat|sign|canalla|tauri' }
Write-Output ('TOTAL_TARGETS ' + @($names).Count)
