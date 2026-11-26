param([string]$Path)
$errors = $null
$tokens = $null
[void][System.Management.Automation.Language.Parser]::ParseFile((Resolve-Path $Path), [ref]$tokens, [ref]$errors)
if ($errors -and $errors.Count -gt 0) {
    foreach ($e in $errors) {
        Write-Output ("line {0} col {1} {2}: {3}" -f $e.Extent.StartLineNumber, $e.Extent.StartColumnNumber, $e.ErrorId, $e.Message)
    }
    exit 1
}
Write-Output "PS_SYNTAX_OK $Path"
