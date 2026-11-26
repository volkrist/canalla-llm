param(
  [string]$Installer = 'apps\desktop\src-tauri\target\release\bundle\nsis\Canalla LLM_1.2.7_x64-setup.exe',
  [string]$Key = (Join-Path $env:USERPROFILE '.canalla-updater\canalla-updater-test.key')
)
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..')).Path
$installerPath = (Resolve-Path (Join-Path $repo $Installer)).Path
Push-Location (Join-Path $repo 'apps\desktop')
try {
  # cmd keeps the empty password argument; PowerShell 5.1 drops it and the CLI would prompt.
  $line = 'npx tauri signer sign -f "' + $Key + '" -p "" "' + $installerPath + '"'
  cmd /c $line
  if ($LASTEXITCODE -ne 0) { throw "SIGNING_FAILED exit=$LASTEXITCODE" }
} finally { Pop-Location }
Write-Output ('SIGNED ' + $installerPath + '.sig')
