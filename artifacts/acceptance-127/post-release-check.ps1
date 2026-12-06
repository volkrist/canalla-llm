# Read-only post-release facts: shortcuts, installed files, Tor proof location.
$ErrorActionPreference = 'Continue'
$shell = New-Object -ComObject WScript.Shell
foreach ($name in @('Desktop', 'StartMenu')) {
  $base = if ($name -eq 'Desktop') { [Environment]::GetFolderPath('Desktop') } else { Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs' }
  Get-ChildItem -Path $base -Recurse -Filter '*Canalla*.lnk' -ErrorAction SilentlyContinue | ForEach-Object {
    $shortcut = $shell.CreateShortcut($_.FullName)
    'SHORTCUT {0} -> {1}' -f $_.FullName, $shortcut.TargetPath
  }
}
$data = Join-Path $env:LOCALAPPDATA 'Alex LLM'
Get-ChildItem -Path (Join-Path $data 'logs') -ErrorAction SilentlyContinue | ForEach-Object { 'LOG ' + $_.Name + ' ' + $_.Length }
Get-ChildItem -Path $data -Recurse -Filter '*tor*' -ErrorAction SilentlyContinue | Select-Object -First 10 | ForEach-Object { 'TORFILE ' + $_.FullName }
