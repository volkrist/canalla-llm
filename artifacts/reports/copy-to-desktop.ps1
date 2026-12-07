$ErrorActionPreference = 'Stop'
$desktop = [Environment]::GetFolderPath('Desktop')
$source = $PSScriptRoot
$files = Get-ChildItem -LiteralPath $source -File | Where-Object {
  $_.Name -like '*FINAL VERIFIED PRODUCT RELEASE*'
}
foreach ($file in $files) {
  $to = Join-Path $desktop $file.Name
  Copy-Item -LiteralPath $file.FullName -Destination $to -Force
  'COPIED {0} {1} bytes' -f $to, (Get-Item -LiteralPath $to).Length
}
