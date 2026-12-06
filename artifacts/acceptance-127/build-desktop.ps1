# Rebuild the release desktop (frontend + Rust + NSIS) with the Gateway URL baked in.
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$desktop = Join-Path $repo 'apps\desktop'
$log = Join-Path $PSScriptRoot 'build-desktop.log'

$env:ALEX_GATEWAY_URL = 'https://gateway.12testers.store'
$env:PATH = (Join-Path $env:USERPROFILE '.cargo\bin') + ';' + $env:PATH
Set-Location $desktop

# npx writes progress to stderr, which Windows PowerShell turns into terminating errors under
# 'Stop'. The exit code is the verdict here, and the full log is kept either way.
$ErrorActionPreference = 'Continue'
& npx tauri build --config (Join-Path $env:TEMP 'canalla-build-noupd.json') *>&1 |
  Tee-Object -FilePath $log
$code = $LASTEXITCODE
$ErrorActionPreference = 'Stop'

$exe = Join-Path $desktop 'src-tauri\target\release\alex-llm.exe'
$version = (Get-Content -LiteralPath (Join-Path $desktop 'package.json') -Raw | ConvertFrom-Json).version
$nsis = Join-Path $desktop "src-tauri\target\release\bundle\nsis\Canalla LLM_${version}_x64-setup.exe"
foreach ($path in @($exe, $nsis)) {
  if (Test-Path -LiteralPath $path) {
    $hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $path).Hash.ToLower()
    'ARTIFACT {0} {1} sha256={2}' -f $path, (Get-Item -LiteralPath $path).Length, $hash
  }
}
'exit={0}' -f $code
exit $code
