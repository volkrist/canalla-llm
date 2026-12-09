# Build the 1.2.10 release candidate: sidecar stamp first, then the NSIS installer.
# Must run inside the MSVC environment (VsDevCmd.bat) so cargo can find link.exe.
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $PSScriptRoot))
if (-not (Test-Path (Join-Path $repo 'AGENTS.md'))) { $repo = 'C:\Users\Volkr\Documents\Codex\2026-09-13\x20\outputs\worktrees\alex-llm\leafy-pass\alex-llm' }
Set-Location $repo
$env:PATH = "$env:USERPROFILE\.cargo\bin;$env:PATH"
$env:TOR_RUNTIME_CACHE = Join-Path $env:USERPROFILE '.canalla-tor'
$log = Join-Path $repo 'artifacts\acceptance-127\release-1.2.10\build-1.2.10.log'
New-Item -ItemType Directory -Force -Path (Split-Path $log) | Out-Null
"[build] HEAD = $(& git -C $repo rev-parse HEAD)" | Out-File -FilePath $log -Encoding utf8
& (Join-Path $repo 'scripts\build-desktop.ps1') -TestBuild *>&1 | Tee-Object -FilePath $log -Append
$code = $LASTEXITCODE
"[build] EXIT=$code" | Tee-Object -FilePath $log -Append
exit $code
