param(
  [string]$Installer = 'apps\desktop\src-tauri\target\release\bundle\nsis\Canalla LLM_1.2.7_x64-setup.exe',
  [string]$KeyPath = (Join-Path $env:USERPROFILE '.canalla-updater\production\canalla-updater-production.key'),
  [string]$Target = 'CanallaLLM/UpdaterSigning/Production'
)
# Signs the rebuilt installer with the production updater key. The password is read from the
# operator's own Credential Manager entry, handed to the signer child only, and cleared afterwards.
# It is never printed, logged or written anywhere.
$ErrorActionPreference = 'Stop'

Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public class UpdaterCred {
  [DllImport("advapi32.dll", SetLastError=true, CharSet=CharSet.Unicode)]
  public static extern bool CredRead(string target, int type, int flags, out IntPtr credential);
  [DllImport("advapi32.dll")]
  public static extern void CredFree(IntPtr buffer);
  [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)]
  public struct CREDENTIAL {
    public int Flags; public int Type; public IntPtr TargetName; public IntPtr Comment;
    public long LastWritten; public int CredentialBlobSize; public IntPtr CredentialBlob;
    public int Persist; public int AttributeCount; public IntPtr Attributes;
    public IntPtr TargetAlias; public IntPtr UserName;
  }
}
"@

$repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..')).Path
$installerPath = (Resolve-Path (Join-Path $repo $Installer)).Path

$ptr = [IntPtr]::Zero
try {
  if (-not [UpdaterCred]::CredRead($Target, 1, 0, [ref]$ptr)) {
    throw "CREDENTIAL_MISSING: $Target"
  }
  $cred = [System.Runtime.InteropServices.Marshal]::PtrToStructure($ptr, [type][UpdaterCred+CREDENTIAL])
  $bytes = New-Object byte[] $cred.CredentialBlobSize
  [System.Runtime.InteropServices.Marshal]::Copy($cred.CredentialBlob, $bytes, 0, $cred.CredentialBlobSize)
  $password = [System.Text.Encoding]::Unicode.GetString($bytes).TrimEnd([char]0)

  $env:TAURI_SIGNING_PRIVATE_KEY_PATH = $KeyPath
  $env:TAURI_SIGNING_PRIVATE_KEY_PASSWORD = $password
  Push-Location (Join-Path $repo 'apps\desktop')
  try {
    & npx tauri signer sign -f $KeyPath $installerPath
    if ($LASTEXITCODE -ne 0) { throw "SIGNING_FAILED exit=$LASTEXITCODE" }
  } finally { Pop-Location }
} finally {
  Remove-Item Env:\TAURI_SIGNING_PRIVATE_KEY_PASSWORD -ErrorAction SilentlyContinue
  Remove-Item Env:\TAURI_SIGNING_PRIVATE_KEY_PATH -ErrorAction SilentlyContinue
  $password = $null
  if ($ptr -ne [IntPtr]::Zero) { [UpdaterCred]::CredFree($ptr) }
}

Write-Output ('SIGNED ' + $installerPath + '.sig')
Write-Output ('SIG_BYTES ' + (Get-Item ($installerPath + '.sig')).Length)
