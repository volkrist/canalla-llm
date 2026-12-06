$desktop = [Environment]::GetFolderPath('Desktop')
$base = 'C:\Users\Volkr\Documents\Codex\2026-09-13\x20\outputs\worktrees\alex-llm\ozone-daisy\alex-llm\artifacts\reports'
foreach ($ext in @('md', 'html')) {
  $name = "CANALLA LLM 1.2.7 — FINAL COMPLETE PRODUCT RELEASE.$ext"
  Copy-Item -LiteralPath (Join-Path $base $name) -Destination (Join-Path $desktop $name) -Force
}
Get-ChildItem -LiteralPath $desktop -Filter '*FINAL COMPLETE*' | Select-Object Name, Length, LastWriteTime
