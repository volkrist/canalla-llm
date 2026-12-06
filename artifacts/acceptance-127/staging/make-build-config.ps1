$ErrorActionPreference = 'Stop'
$path = Join-Path $env:TEMP 'canalla-build-noupd.json'
'{"bundle":{"createUpdaterArtifacts":false}}' | Set-Content -LiteralPath $path -Encoding UTF8
Write-Output $path
