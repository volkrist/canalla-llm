$ErrorActionPreference = 'Stop'
$desktop = [Environment]::GetFolderPath('Desktop')
$files = Get-ChildItem -LiteralPath $PSScriptRoot -File | Where-Object {
  $_.Name -like '*FINAL COMPLETE PRODUCT REPORT*'
}
foreach ($file in $files) {
  $to = Join-Path $desktop $file.Name
  Copy-Item -LiteralPath $file.FullName -Destination $to -Force
  'COPIED {0} {1} bytes' -f $to, (Get-Item -LiteralPath $to).Length
}
