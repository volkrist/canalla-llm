param([Parameter(Mandatory = $true)][string]$Path)
$tokens = $null
$errors = $null
[void][System.Management.Automation.Language.Parser]::ParseFile((Resolve-Path -LiteralPath $Path).Path, [ref]$tokens, [ref]$errors)
if ($errors.Count -eq 0) {
  Write-Output 'PARSE_OK'
} else {
  $errors | ForEach-Object { Write-Output ("{0}:{1} {2}" -f $_.Extent.StartLineNumber, $_.Extent.StartColumnNumber, $_.Message) }
  exit 1
}
