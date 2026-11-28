# Copy the report just written in this folder (md + self-contained html) to the Windows Desktop.
# Files are found by age, so no non-ASCII literal has to survive PowerShell's ANSI parsing.
$desktop = [Environment]::GetFolderPath('Desktop')
$cutoff = (Get-Date).AddMinutes(-30)
Get-ChildItem -LiteralPath $PSScriptRoot -File |
  Where-Object { $_.Extension -in @('.md', '.html') -and $_.LastWriteTime -gt $cutoff } |
  ForEach-Object {
    $to = Join-Path $desktop $_.Name
    Copy-Item -LiteralPath $_.FullName -Destination $to -Force
    $hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $to).Hash.ToLower()
    '{0} {1} bytes sha256={2}' -f $to, (Get-Item -LiteralPath $to).Length, $hash
  }
