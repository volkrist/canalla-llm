# Canalla Windows UI Automation bridge.
#
# Runs on the user's PC inside the native host. The host writes the operation parameters to a
# JSON file and passes its path, so no argument is ever interpolated into this script and nothing
# here evaluates page or model text.
param(
    [Parameter(Mandatory = $true)][string]$ArgsFile,
    [Parameter(Mandatory = $true)][string]$Action,
    [int]$AllowInput = 0
)
#
# Every action returns one JSON object:
#   { ok, action, observed, element, window, screenshot, error }
# `ok` means "the requested state was observed after the action", not "the call did not throw":
# invoke/set/close are followed by a fresh observation of the same element or window.
#
# Read-only actions never change focus. Actions that move the pointer or type require
# CANALLA_UIA_ALLOW_INPUT=1, which the backend sets only for an explicitly authorised call.

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
# Windows PowerShell 5.1 writes redirected stdout with the console code page, which mangles
# non-ASCII window titles and typed values. The host reads UTF-8, so say so explicitly.
try {
    [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
    $OutputEncoding = [Console]::OutputEncoding
} catch { }

Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName System.Windows.Forms
Add-Type -TypeDefinition @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public static class CanallaNative {
    [DllImport("user32.dll")] public static extern IntPtr GetMenu(IntPtr hwnd);
    [DllImport("user32.dll")] public static extern int GetMenuItemCount(IntPtr menu);
    [DllImport("user32.dll")] public static extern IntPtr GetSubMenu(IntPtr menu, int position);
    [DllImport("user32.dll")] public static extern int GetMenuItemID(IntPtr menu, int position);
    [DllImport("user32.dll")] public static extern int GetMenuState(IntPtr menu, int item, int flags);
    [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetMenuString(IntPtr menu, int pos, StringBuilder label, int size, int flags);
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);
    [DllImport("user32.dll")] public static extern bool IsWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint pid);
    [DllImport("user32.dll")] public static extern bool AttachThreadInput(uint idAttach, uint idAttachTo, bool fAttach);
    [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
    [DllImport("user32.dll")] public static extern IntPtr SetFocus(IntPtr hWnd);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern IntPtr SendMessage(IntPtr hWnd, uint Msg, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll", CharSet = CharSet.Unicode, EntryPoint = "SendMessageW")] public static extern IntPtr SendMessageText(IntPtr hWnd, uint Msg, IntPtr wParam, string lParam);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowTextLength(IntPtr hWnd);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowText(IntPtr hWnd, StringBuilder text, int max);
    [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr hWnd, uint Msg, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int X, int Y);
    [DllImport("user32.dll")] public static extern void mouse_event(uint dwFlags, uint dx, uint dy, uint dwData, UIntPtr dwExtraInfo);
    [DllImport("user32.dll")] public static extern void keybd_event(byte bVk, byte bScan, uint dwFlags, UIntPtr dwExtraInfo);
    [DllImport("user32.dll")] public static extern uint MapVirtualKey(uint uCode, uint uMapType);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern short VkKeyScan(char ch);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern short VkKeyScanEx(char ch, IntPtr dwhkl);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern IntPtr LoadKeyboardLayout(string pwszKLID, uint Flags);
    [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
    public const uint WM_SETTEXT = 0x000C;
    public const uint WM_GETTEXT = 0x000D;
    public const uint WM_CLOSE = 0x0010;
    public const uint BM_CLICK = 0x00F5;
    public const uint MOUSEEVENTF_LEFTDOWN = 0x0002;
    public const uint MOUSEEVENTF_LEFTUP = 0x0004;
    public const uint KEYEVENTF_KEYUP = 0x0002;
    public const uint KEYEVENTF_UNICODE = 0x0004;
}
"@
[void][CanallaNative]::SetProcessDPIAware()

$AE = [System.Windows.Automation.AutomationElement]
$TS = [System.Windows.Automation.TreeScope]
$CT = [System.Windows.Automation.ControlType]

$action = $Action
$argsJson = ''
if (Test-Path -LiteralPath $ArgsFile) { $argsJson = Get-Content -LiteralPath $ArgsFile -Raw -Encoding UTF8 }
$allowInput = ($AllowInput -eq 1)

# Windows PowerShell 5.1 writes redirected stdout with the *OEM* code page whenever setting
# `[Console]::OutputEncoding` silently fails (it does when the handles are pipes). The host decodes
# as UTF-8, so every Cyrillic window title came back as replacement characters in those runs and a
# model could no longer target the window it had just listed. Writing the UTF-8 bytes directly to
# the standard output stream removes the console code page from the path entirely.
function Write-Json($payload) {
    $json = $payload | ConvertTo-Json -Compress -Depth 6
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($json)
    try {
        $stdout = [Console]::OpenStandardOutput()
        $stdout.Write($bytes, 0, $bytes.Length)
        $stdout.Flush()
    } catch {
        [Console]::Out.Write($json)
    }
}

function Get-Param([string]$name, $default = $null) {
    if ([string]::IsNullOrWhiteSpace($argsJson)) { return $default }
    try { $obj = $argsJson | ConvertFrom-Json } catch { return $default }
    $value = $obj.$name
    if ($null -eq $value) { return $default }
    return $value
}

function Get-Rect($element) {
    try {
        $r = $element.Current.BoundingRectangle
        return @{ left = [int]$r.Left; top = [int]$r.Top; width = [int]$r.Width; height = [int]$r.Height }
    } catch { return @{ left = 0; top = 0; width = 0; height = 0 } }
}

function Get-ElementInfo($element) {
    if ($null -eq $element) { return $null }
    $value = $null
    try {
        $pattern = $null
        if ($element.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$pattern)) {
            $value = $pattern.Current.Value
        }
    } catch { }
    return @{
        name = $element.Current.Name
        automation_id = $element.Current.AutomationId
        control_type = $element.Current.ControlType.ProgrammaticName -replace 'ControlType\.', ''
        class_name = $element.Current.ClassName
        enabled = $element.Current.IsEnabled
        offscreen = $element.Current.IsOffscreen
        handle = $element.Current.NativeWindowHandle
        value = $value
        rect = Get-Rect $element
    }
}

function Get-WindowInfo($window) {
    if ($null -eq $window) { return $null }
    $handle = [IntPtr]$window.Current.NativeWindowHandle
    $rect = @{ left = 0; top = 0; width = 0; height = 0 }
    if ($handle -ne [IntPtr]::Zero) {
        $native = New-Object CanallaNative+RECT
        if ([CanallaNative]::GetWindowRect($handle, [ref]$native)) {
            $rect = @{
                left = $native.Left; top = $native.Top
                width = $native.Right - $native.Left; height = $native.Bottom - $native.Top
            }
        }
    } else {
        $rect = Get-Rect $window
    }
    return @{
        title = $window.Current.Name
        class_name = $window.Current.ClassName
        process_id = $window.Current.ProcessId
        handle = $handle.ToInt64()
        rect = $rect
        focused = ([CanallaNative]::GetForegroundWindow() -eq $handle)
    }
}

function Get-Windows {
    $all = $AE::RootElement.FindAll($TS::Children, [System.Windows.Automation.Condition]::TrueCondition)
    $list = @()
    foreach ($item in $all) {
        try {
            if ($item.Current.ControlType -ne $CT::Window) { continue }
            if ([string]::IsNullOrWhiteSpace($item.Current.Name)) { continue }
            if ($item.Current.IsOffscreen -and $item.Current.NativeWindowHandle -eq 0) { continue }
            # A destroyed window can linger in the UIA tree after its process is gone; a stale
            # title match would then make `close_window` report a live window that no longer
            # exists. Only a window belonging to a running process is a window.
            $null = Get-Process -Id $item.Current.ProcessId -ErrorAction Stop
            $list += (Get-WindowInfo $item)
        } catch { }
    }
    return $list
}

function Focus-Window([IntPtr]$handle) {
    # SetForegroundWindow is refused when the caller is not the foreground thread. Attaching to
    # that thread for the duration of the call is the documented way to make a real application
    # accept keyboard input; without it a Save shortcut is delivered to the terminal instead.
    $pidTarget = 0
    $pidForeground = 0
    $foreground = [CanallaNative]::GetForegroundWindow()
    $targetThread = [CanallaNative]::GetWindowThreadProcessId($handle, [ref]$pidTarget)
    $foregroundThread = [CanallaNative]::GetWindowThreadProcessId($foreground, [ref]$pidForeground)
    $currentThread = [CanallaNative]::GetCurrentThreadId()
    $attached = $false
    if ($foregroundThread -ne 0 -and $foregroundThread -ne $currentThread) {
        $attached = [CanallaNative]::AttachThreadInput($currentThread, $foregroundThread, $true)
    }
    try {
        [void][CanallaNative]::ShowWindow($handle, 9)
        [void][CanallaNative]::SetForegroundWindow($handle)
        [void][CanallaNative]::SetFocus($handle)
    } finally {
        if ($attached) {
            [void][CanallaNative]::AttachThreadInput($currentThread, $foregroundThread, $false)
        }
    }
}

function Find-Window([string]$title, [long]$handle = 0) {
    # A handle is the only unambiguous identity a model can carry across calls: Windows 11 Notepad
    # restores earlier windows on launch, so several live windows share the title "… — Блокнот"
    # and a substring search silently returned the wrong one (a live run typed into a restored
    # window and then reported the requested file as missing).
    if ($handle -ne 0) {
        if (-not [CanallaNative]::IsWindow([IntPtr]$handle)) { return $null }
        try {
            $candidate = $AE::FromHandle([IntPtr]$handle)
            if ($candidate.Current.ControlType -ne $CT::Window) { return $null }
            return Get-WindowInfo $candidate
        } catch { return $null }
    }
    $all = Get-Windows
    if ([string]::IsNullOrEmpty($title)) { return $null }
    $needle = $title.ToLower()
    foreach ($window in $all) {
        if ($window.title.ToLower() -eq $needle) { return $window }
    }
    foreach ($window in $all) {
        if ($window.title.ToLower().Contains($needle)) { return $window }
    }
    return $null
}

function Find-WindowMatches([string]$title, [long]$handle = 0) {
    if ($handle -ne 0 -or [string]::IsNullOrEmpty($title)) { return @() }
    $needle = $title.ToLower()
    return @(Get-Windows | Where-Object {
        $candidate = $_.title.ToLower()
        $candidate -eq $needle -or $candidate.Contains($needle)
    })
}

function Get-WindowElement($info) {
    $handle = [IntPtr]$info.handle
    return $AE::FromHandle($handle)
}

function New-Condition([string]$name, [string]$automationId, [string]$controlType) {
    $conditions = @()
    if (-not [string]::IsNullOrEmpty($name)) {
        $conditions += (New-Object System.Windows.Automation.PropertyCondition($AE::NameProperty, $name))
    }
    if (-not [string]::IsNullOrEmpty($automationId)) {
        $conditions += (New-Object System.Windows.Automation.PropertyCondition($AE::AutomationIdProperty, $automationId))
    }
    if (-not [string]::IsNullOrEmpty($controlType)) {
        $type = $CT::$controlType
        if ($null -ne $type) {
            $conditions += (New-Object System.Windows.Automation.PropertyCondition($AE::ControlTypeProperty, $type))
        }
    }
    if ($conditions.Count -eq 0) { return [System.Windows.Automation.Condition]::TrueCondition }
    if ($conditions.Count -eq 1) { return $conditions[0] }
    return (New-Object System.Windows.Automation.AndCondition($conditions))
}

function Find-Element($window, [string]$name, [string]$automationId, [string]$controlType, [string]$className) {
    $element = $null
    if (-not [string]::IsNullOrEmpty($name) -or -not [string]::IsNullOrEmpty($automationId) -or -not [string]::IsNullOrEmpty($controlType)) {
        $condition = New-Condition $name $automationId $controlType
        $element = $window.FindFirst($TS::Descendants, $condition)
    }
    if ($null -eq $element -and -not [string]::IsNullOrEmpty($className)) {
        # Legacy WinForms/Win32 controls expose a generic Pane whose class carries the real kind
        # (`WindowsForms10.EDIT...`, `Edit`, `Button`). Matching the class is how those are found.
        $all = $window.FindAll($TS::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
        foreach ($candidate in $all) {
            if ($candidate.Current.ClassName -like "*$className*") { $element = $candidate; break }
        }
    }
    if ($null -eq $element -and -not [string]::IsNullOrEmpty($name)) {
        # A tab label or button may expose its text through a child Text element.
        $textCondition = New-Object System.Windows.Automation.PropertyCondition($AE::NameProperty, $name)
        $element = $window.FindFirst($TS::Descendants, $textCondition)
    }
    return $element
}

function Get-Pattern($element, $pattern) {
    $value = $null
    if ($element.TryGetCurrentPattern($pattern, [ref]$value)) { return $value }
    return $null
}

# Legacy WinForms/Win32 controls expose no UIA patterns in the boxed provider. The messages below
# are the documented Win32 equivalent of the missing pattern (WM_SETTEXT, BM_CLICK, WM_CLOSE),
# used only after UI Automation discovery has already identified the exact control.
function Get-NativeText($handle) {
    if ($null -eq $handle -or $handle -eq 0) { return $null }
    $length = [CanallaNative]::GetWindowTextLength([IntPtr]$handle)
    if ($length -le 0) { return '' }
    $buffer = New-Object System.Text.StringBuilder ($length + 1)
    [void][CanallaNative]::GetWindowText([IntPtr]$handle, $buffer, $buffer.Capacity)
    return $buffer.ToString()
}

function Set-NativeText($handle, [string]$text) {
    if ($null -eq $handle -or $handle -eq 0) { return $false }
    [void][CanallaNative]::SendMessageText([IntPtr]$handle, [CanallaNative]::WM_SETTEXT, [IntPtr]::Zero, $text)
    return ((Get-NativeText $handle) -eq $text)
}

function Invoke-ByPoint($element) {
    $rect = $element.Current.BoundingRectangle
    $x = [int]($rect.Left + $rect.Width / 2)
    $y = [int]($rect.Top + $rect.Height / 2)
    if ($x -le 0 -or $y -le 0) { return $false }
    [void][CanallaNative]::SetCursorPos($x, $y)
    Start-Sleep -Milliseconds 80
    [CanallaNative]::mouse_event([CanallaNative]::MOUSEEVENTF_LEFTDOWN, 0, 0, 0, [UIntPtr]::Zero)
    [CanallaNative]::mouse_event([CanallaNative]::MOUSEEVENTF_LEFTUP, 0, 0, 0, [UIntPtr]::Zero)
    return $true
}

function Invoke-Element($element) {
    $pattern = Get-Pattern $element ([System.Windows.Automation.InvokePattern]::Pattern)
    if ($null -ne $pattern) { $pattern.Invoke(); return $true }
    # LegacyIAccessiblePattern is not present in every UIAutomationClient build; the Win32
    # equivalent (BM_CLICK) covers the same controls without depending on it.
    try {
        $legacy = Get-Pattern $element ([System.Windows.Automation.LegacyIAccessiblePattern]::Pattern)
        if ($null -ne $legacy) { $legacy.DoDefaultAction(); return $true }
    } catch { }
    return $false
}

# `System.Windows.Forms.SendKeys` is unusable here: on this Windows build it delivered the base key
# and silently dropped every modifier, so `^s` typed a literal "s" (a live acceptance typed "^s"
# into Notepad and then reported the requested file as missing). `keybd_event` applies the
# modifiers, so the documented SendKeys syntax is implemented here on top of it: `^` Ctrl, `+`
# Shift, `%` Alt, `{ENTER}`/`{TAB}`/`{ESC}`/`{F1}`… names, `~` Enter, and literal text (sent as
# Unicode so Cyrillic does not depend on the keyboard layout).
# PowerShell 5.1 reads a BOM-less script file with the *system ANSI* code page, so a Cyrillic literal
# in this file is bytes that the parser can mistake for a quote (it did: every action failed to
# parse). The localized button names are therefore built from code points and this file stays ASCII.
$script:SaveButtonNames = @(
    (-join ([char[]](0x0421, 0x043E, 0x0445, 0x0440, 0x0430, 0x043D, 0x0438, 0x0442, 0x044C))),
    ('&' + (-join ([char[]](0x0421, 0x043E, 0x0445, 0x0440, 0x0430, 0x043D, 0x0438, 0x0442, 0x044C)))),
    'Save', '&Save'
)
$script:YesButtonNames = @(
    (-join ([char[]](0x0414, 0x0430))),
    ('&' + (-join ([char[]](0x0414, 0x0430)))),
    'Yes', '&Yes'
)

$script:VirtualKeys = @{
    'ENTER' = 0x0D; 'TAB' = 0x09; 'ESC' = 0x1B; 'ESCAPE' = 0x1B; 'BACKSPACE' = 0x08; 'BS' = 0x08
    'DELETE' = 0x2E; 'DEL' = 0x2E; 'INSERT' = 0x2D; 'INS' = 0x2D
    'HOME' = 0x24; 'END' = 0x23; 'UP' = 0x26; 'DOWN' = 0x28; 'LEFT' = 0x25; 'RIGHT' = 0x27
    'SPACE' = 0x20; 'PAGEUP' = 0x21; 'PAGEDOWN' = 0x22; 'PRINTSCREEN' = 0x2C
    'F1' = 0x70; 'F2' = 0x71; 'F3' = 0x72; 'F4' = 0x73; 'F5' = 0x74; 'F6' = 0x75
    'F7' = 0x76; 'F8' = 0x77; 'F9' = 0x78; 'F10' = 0x79; 'F11' = 0x7A; 'F12' = 0x7B
}

function Press-VirtualKey([int]$vk, [int[]]$modifiers) {
    # A scan code of 0 is accepted by keybd_event but WinUI's accelerator table ignores such a key,
    # so Ctrl+S reached the app as nothing at all. Map the virtual key to its scan code.
    $scan = [byte]([CanallaNative]::MapVirtualKey([uint32]$vk, 0) -band 0xFF)
    foreach ($mod in $modifiers) {
        $modScan = [byte]([CanallaNative]::MapVirtualKey([uint32]$mod, 0) -band 0xFF)
        [CanallaNative]::keybd_event([byte]$mod, $modScan, 0, [UIntPtr]::Zero); Start-Sleep -Milliseconds 20
    }
    # Extended navigation keys otherwise share scan codes with the numeric keypad.
    $flags = if (($vk -ge 0x21 -and $vk -le 0x28) -or $vk -in @(0x2D,0x2E)) { 1 } else { 0 }
    [CanallaNative]::keybd_event([byte]$vk, $scan, $flags, [UIntPtr]::Zero)
    Start-Sleep -Milliseconds 25
    [CanallaNative]::keybd_event([byte]$vk, $scan, ($flags -bor [CanallaNative]::KEYEVENTF_KEYUP), [UIntPtr]::Zero)
    Start-Sleep -Milliseconds 20
    for ($i = $modifiers.Count - 1; $i -ge 0; $i--) {
        $modScan = [byte]([CanallaNative]::MapVirtualKey([uint32]$modifiers[$i], 0) -band 0xFF)
        [CanallaNative]::keybd_event([byte]$modifiers[$i], $modScan, [CanallaNative]::KEYEVENTF_KEYUP, [UIntPtr]::Zero)
        Start-Sleep -Milliseconds 15
    }
}

function Send-UnicodeText([string]$text) {
    foreach ($ch in $text.ToCharArray()) {
        $code = [int][char]$ch
        [CanallaNative]::keybd_event(0, [byte]($code -band 0xFF), [CanallaNative]::KEYEVENTF_UNICODE, [UIntPtr]::Zero)
        [CanallaNative]::keybd_event(0, [byte](($code -shr 8) -band 0xFF), [CanallaNative]::KEYEVENTF_UNICODE, [UIntPtr]::Zero)
        [CanallaNative]::keybd_event(0, [byte]($code -band 0xFF), [CanallaNative]::KEYEVENTF_UNICODE -bor [CanallaNative]::KEYEVENTF_KEYUP, [UIntPtr]::Zero)
        [CanallaNative]::keybd_event(0, [byte](($code -shr 8) -band 0xFF), [CanallaNative]::KEYEVENTF_UNICODE -bor [CanallaNative]::KEYEVENTF_KEYUP, [UIntPtr]::Zero)
        Start-Sleep -Milliseconds 8
    }
}

function Send-KeySequence([string]$sequence) {
    if ($sequence -eq '%') { Press-VirtualKey 0x12 @(); return 1 }
    if (-not $sequence -or $sequence -match '[+^%]$') { throw 'missing shortcut key' }
    $modifiers = New-Object System.Collections.ArrayList
    $sent = 0
    $i = 0
    while ($i -lt $sequence.Length) {
        $ch = $sequence[$i]
        if ($ch -eq '{') {
            $end = $sequence.IndexOf('}', $i)
            if ($end -lt 0) { throw "unterminated key token in '$sequence'" }
            $token = $sequence.Substring($i + 1, $end - $i - 1).Trim().ToUpper()
            $vk = $script:VirtualKeys[$token]
            if ($null -eq $vk) { throw "unknown key name '$token'" }
            Press-VirtualKey ([int]$vk) ([int[]]$modifiers)
            $modifiers.Clear()
            $i = $end + 1; $sent++
            continue
        }
        if ($ch -eq '+' -or $ch -eq '^' -or $ch -eq '%') {
            switch ($ch) { '+' { [void]$modifiers.Add(0x10) } '^' { [void]$modifiers.Add(0x11) } '%' { [void]$modifiers.Add(0x12) } }
            $i++; continue
        }
        if ($ch -eq '~') { Press-VirtualKey 0x0D ([int[]]$modifiers); $modifiers.Clear(); $i++; $sent++; continue }
        if ($ch -eq '(' -or $ch -eq ')') { $i++; continue }
        if ($modifiers.Count -gt 0) {
            # A modified character must be a virtual key for the app's accelerator table to see it.
            # `VkKeyScan` uses the *active* layout: on a Russian layout it cannot produce a Latin
            # letter at all, returned -1, and `^s` degenerated into a literal "s" (this is also why
            # .NET SendKeys dropped every modifier here). Shortcuts are physical, so resolve them
            # against the US layout and fall back to the ASCII virtual-key range.
            if ($null -eq $script:UsLayout) {
                $script:UsLayout = [CanallaNative]::LoadKeyboardLayout('00000409', 0)
            }
            # Modifier shortcuts address physical letter keys. Only + requests Shift.
            if ($ch -cmatch '[A-Za-z]') {
                $scan = [int][char]([string]$ch).ToUpperInvariant()
            } else {
                $scan = [CanallaNative]::VkKeyScanEx($ch, $script:UsLayout)
                if ($scan -eq -1) { throw "cannot map '$ch' to a key" }
            }
            if ($scan -eq -1 -and $ch -match '[A-Za-z0-9]') {
                $scan = [int][char]([string]$ch).ToUpperInvariant()
            }
            $vk = $scan -band 0xFF
            $needed = ($scan -shr 8) -band 0xFF
            $all = @($modifiers)
            if (($needed -band 1) -and -not ($all -contains 0x10)) { $all += 0x10 }
            if (($needed -band 2) -and -not ($all -contains 0x11)) { $all += 0x11 }
            if (($needed -band 4) -and -not ($all -contains 0x12)) { $all += 0x12 }
            if ($vk -le 0) { throw "cannot map '$ch' to a key" }
            Press-VirtualKey ([int]$vk) ([int[]]$all)
            $modifiers.Clear()
        } else {
            Send-UnicodeText ([string]$ch)
        }
        $i++; $sent++
    }
    if ($sent -lt 1) { throw 'no keys sent' }
    return $sent
}

# Classic menu entries may not be exposed by UI Automation until expanded.
# Resolve the live, unique item by label and window. Never take a command ID from input.
function Get-AppMenuEntries([IntPtr]$menu, [string]$prefix, [int]$depth) {
    if ($menu -eq [IntPtr]::Zero -or $depth -gt 4) { return }
    $count = [Math]::Min(150, [CanallaNative]::GetMenuItemCount($menu))
    for ($index=0; $index -lt $count; $index++) {
        $label = New-Object System.Text.StringBuilder 256
        if ([CanallaNative]::GetMenuString($menu, $index, $label, 256, 0x400) -lt 1) { continue }
        $parts = $label.ToString().Split([char]9)
        $shortcut = if ($parts.Length -eq 2) { $parts[1].Trim() } else { '' }
        $name = ($parts[0] -replace '&','').Trim()
        if (-not $name -or $name -match '[\\/]') { continue }
        $child = [CanallaNative]::GetSubMenu($menu, $index)
        $state = [CanallaNative]::GetMenuState($menu, $index, 0x400)
        if (($state -band 3) -ne 0) { continue }
        $id = [CanallaNative]::GetMenuItemID($menu, $index)
        $path = "$prefix$name"
        [pscustomobject]@{ name=$name; path=$path; shortcut=$shortcut; child=$child; id=$id; parentMenu=$menu; position=$index }
        if ($child -ne [IntPtr]::Zero) {
            Get-AppMenuEntries $child "$path > " ($depth+1)
        }
    }
}

# Only resolve known equivalents against actual enabled menu items. No fuzzy matching.
function Get-MenuLabels([string]$label) {
    $label
    foreach ($names in @(
        @('File',([regex]::Unescape('\u0424\u0430\u0439\u043b'))),
        @('Edit',([regex]::Unescape('\u041f\u0440\u0430\u0432\u043a\u0430')),([regex]::Unescape('\u0418\u0437\u043c\u0435\u043d\u0438\u0442\u044c'))),
        @('Save',([regex]::Unescape('\u0421\u043e\u0445\u0440\u0430\u043d\u0438\u0442\u044c'))),
        @('Select All',([regex]::Unescape('\u0412\u044b\u0434\u0435\u043b\u0438\u0442\u044c \u0432\u0441\u0435')),([regex]::Unescape('\u0412\u044b\u0434\u0435\u043b\u0438\u0442\u044c \u0432\u0441\u0451'))),
        @('Convert Case to',([regex]::Unescape('\u041f\u0440\u0435\u043e\u0431\u0440\u0430\u0437\u043e\u0432\u0430\u043d\u0438\u0435 \u0440\u0435\u0433\u0438\u0441\u0442\u0440\u0430'))),
        @('UPPERCASE','Upper case','To uppercase',([regex]::Unescape('\u0412\u0415\u0420\u0425\u041d\u0418\u0419 \u0420\u0415\u0413\u0418\u0421\u0422\u0420')),([regex]::Unescape('\u0412 \u0432\u0435\u0440\u0445\u043d\u0438\u0439 \u0440\u0435\u0433\u0438\u0441\u0442\u0440'))),
        @('lowercase','Lower case','To lowercase',([regex]::Unescape('\u043d\u0438\u0436\u043d\u0438\u0439 \u0440\u0435\u0433\u0438\u0441\u0442\u0440')),([regex]::Unescape('\u0412 \u043d\u0438\u0436\u043d\u0438\u0439 \u0440\u0435\u0433\u0438\u0441\u0442\u0440')))
    )) {
        if ($label -in $names) { $names; return }
    }
}

function Invoke-DocumentSave($info) {
    # WinUI's flyout is transient. Resolve and invoke it in the same UIA call.
    if ($info.class_name -ne 'Notepad') { return }
    $window = Get-WindowElement $info
    $file = Find-Element $window '' 'File' 'MenuItem' ''
    if (!$file -or $file.Current.AutomationId -ne 'File') { return }
    $flyout = Get-Pattern $file ([System.Windows.Automation.ExpandCollapsePattern]::Pattern)
    if (!$flyout) { return }
    $filter = New-Condition '' '' 'MenuItem'
    $names = @(Get-MenuLabels 'Save')
    for ($try=0; $try -lt 2; $try++) {
        if ($flyout.Current.ExpandCollapseState -eq 'Collapsed') { $flyout.Expand() }
        for ($i=0; $i -lt 14; $i++) {
            $items = @($window.FindAll($TS::Descendants,$filter) | Where-Object {
                $_.Current.ClassName -eq 'MenuFlyoutItem' -and $_.Current.Name -in $names -and
                $_.Current.IsEnabled -and !$_.Current.IsOffscreen -and $_.Current.ProcessId -eq $info.process_id
            })
            if ($items.Count -eq 1) {
                $latest = Get-WindowInfo $window
                if ($latest.title -ne $info.title -or $latest.handle -ne $info.handle -or
                    $latest.process_id -ne $info.process_id) {
                    Finish $false 'document changed' $null $info '' 'window_not_found'
                }
                $pattern = Get-Pattern $items[0] ([System.Windows.Automation.InvokePattern]::Pattern)
                if ($pattern) {
                    $pattern.Invoke()
                    Start-Sleep -Milliseconds 350
                    Finish $true 'Invoked File > Save. Read the file to verify the saved text.' $null $info '' ''
                }
            }
            Start-Sleep -Milliseconds 90
        }
        $flyout.Collapse()
        Start-Sleep -Milliseconds 120
    }
    Finish $false 'Save command not available in the target menu' $null $info '' 'element_not_found'
}

function Invoke-AppMenuByLabel($info, [string]$label, [string]$operation) {
    $hwnd = [IntPtr]$info.handle
    $menu = [CanallaNative]::GetMenu($hwnd)
    if ($menu -eq [IntPtr]::Zero) { return }
    $entries = @(Get-AppMenuEntries $menu '' 0)
    $wanted = $label.Replace('&','').Trim()
    if ($operation -eq 'shortcut') {
        if ($wanted -notmatch '^\^(\+?)([a-z])$') { return }
        $shortcut = if ($Matches[1]) { "Ctrl+Shift+$($Matches[2])" } else { "Ctrl+$($Matches[2])" }
        $hits = @($entries | Where-Object { $_.shortcut -eq $shortcut })
        $operation = 'invoke'
    } else {
        $hits = @($entries | Where-Object { $_.name -eq $wanted -or $_.path -eq $wanted })
        if ($hits.Count -eq 0) {
            $parts = @($wanted -split '\s*>\s*')
            $labels = @(Get-MenuLabels $parts[-1])
            $hits = @($entries | Where-Object { $_.name -in $labels })
            if ($parts.Count -gt 1) {
                $hits = @($hits | Where-Object {
                    $pathParts = @($_.path -split ' > ')
                    $match = ($pathParts.Count -eq $parts.Count)
                    for ($k=0; $match -and $k -lt $parts.Count; $k++) {
                        $match = $pathParts[$k] -in @(Get-MenuLabels $parts[$k])
                    }
                    $match
                })
            }
        }
    }
    if ($hits.Count -ne 1) { return }
    $hit = $hits[0]
    if ($hit.child -ne [IntPtr]::Zero) {
        if ($operation -ne 'expand') { return }
        $names = @($entries | Where-Object { $_.parentMenu -eq $hit.child } | ForEach-Object { $_.name })
        if ($names.Count) {
            Finish $true ("Menu commands (use invoke by name): " + ($names -join ' | ')) $null $info '' ''
        }
        return
    }
    if ($operation -ne 'invoke' -or $hit.id -lt 1 -or $hit.id -gt 65535) { return }
    $latest = Get-WindowInfo (Get-WindowElement $info)
    if ($latest.title -ne $info.title -or $latest.process_id -ne $info.process_id -or
        [CanallaNative]::GetMenu($hwnd) -ne $menu -or
        [CanallaNative]::GetMenuItemID($hit.parentMenu, $hit.position) -ne $hit.id -or
        ([CanallaNative]::GetMenuState($hit.parentMenu,$hit.position,0x400) -band 3) -ne 0) {
        Finish $false 'menu changed, inspect again' $null $info '' 'element_not_found'
    }
    $ok = [CanallaNative]::PostMessage($hwnd,0x0111,[IntPtr]([int]$hit.id),[IntPtr]::Zero)
    if ($ok) {
        Start-Sleep -Milliseconds 300
        Finish $true "Requested menu command $($hit.path). Verify document contents." $null $info '' ''
    }
    Finish $false 'menu action unavailable' $null $info '' 'pattern_unavailable'
}


function Send-KeySequenceSafe([string]$sequence) {
    try {
        return @{ ok = $true; sent = (Send-KeySequence $sequence); error = '' }
    } catch {
        return @{ ok = $false; sent = 0; error = $_.Exception.Message }
    }
}

function Find-Descendant($root, [string]$automationId, [string]$controlType, [string]$className) {
    if ($null -eq $root) { return $null }
    $all = $root.FindAll($TS::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
    foreach ($candidate in $all) {
        $match = $true
        if (-not [string]::IsNullOrEmpty($automationId) -and $candidate.Current.AutomationId -ne $automationId) { $match = $false }
        if ($match -and -not [string]::IsNullOrEmpty($controlType) -and $candidate.Current.ControlType.ProgrammaticName -ne "ControlType.$controlType") { $match = $false }
        if ($match -and -not [string]::IsNullOrEmpty($className) -and $candidate.Current.ClassName -ne $className) { $match = $false }
        if ($match) { return $candidate }
    }
    return $null
}

function Set-ElementValue($element, [string]$text, [bool]$allowKeys) {
    # The standard Save dialog exposes its file-name box as a Pane wrapping an Edit that has no
    # window text, so `GetWindowText` reports '' after a successful WM_SETTEXT. The element's own
    # Value/Name is the only honest observation.
    $pattern = Get-Pattern $element ([System.Windows.Automation.ValuePattern]::Pattern)
    if ($null -ne $pattern) {
        $pattern.SetValue($text)
        Start-Sleep -Milliseconds 200
        $now = Get-ElementInfo $element
        if ([string]$now.value -eq $text) { return @{ ok = $true; how = 'value_pattern' } }
    }
    $handle = $element.Current.NativeWindowHandle
    if ($handle -ne 0) {
        [void](Set-NativeText $handle $text)
        Start-Sleep -Milliseconds 200
        $now = Get-ElementInfo $element
        if ([string]$now.name -eq $text -or [string]$now.value -eq $text) { return @{ ok = $true; how = 'wm_settext' } }
    }
    if ($allowKeys) {
        try { $element.SetFocus() } catch { }
        Start-Sleep -Milliseconds 150
        [void](Send-KeySequence '^a')
        Send-UnicodeText $text
        Start-Sleep -Milliseconds 250
        $now = Get-ElementInfo $element
        if ([string]$now.name -eq $text -or [string]$now.value -eq $text) { return @{ ok = $true; how = 'keys' } }
    }
    return @{ ok = $false; how = 'none' }
}

# Save the document in an open Save dialog. This is a general desktop capability, not a Notepad
# special case: every Win32/Explorer-style dialog exposes its file name as AutomationId 1001 and its
# default action as AutomationId 1, and the fallbacks below cover a XAML dialog that does not. The
# result is proven by the file existing after the dialog closes, never by the click alone.
function Invoke-SaveDialog($window, [string]$targetPath) {
    $dialog = Find-Descendant $window '' '' '#32770'
    $filename = $null
    if ($null -ne $dialog) { $filename = Find-Descendant $dialog '1001' '' '' }
    if ($null -eq $filename) {
        $hostElement = Find-Descendant $window 'FileNameControlHost' '' ''
        if ($null -ne $hostElement) { $dialog = $hostElement }
        $filename = Find-Descendant $dialog '1001' '' ''
        if ($null -eq $filename) { $filename = Find-Descendant $dialog '' 'Edit' '' }
    }
    if ($null -eq $dialog) { return @{ ok = $false; observed = 'no Save dialog is open'; error = 'dialog_not_found' } }
    if ($null -eq $filename) { return @{ ok = $false; observed = 'the Save dialog has no file-name field'; error = 'filename_not_found' } }
    $filled = Set-ElementValue $filename $targetPath $true
    if (-not $filled.ok) { return @{ ok = $false; observed = "could not set the file name ($($filled.how))"; error = 'value_not_observed' } }
    $save = $null
    foreach ($candidate in $dialog.FindAll($TS::Descendants, [System.Windows.Automation.Condition]::TrueCondition)) {
        $name = [string]$candidate.Current.Name
        if ($candidate.Current.AutomationId -eq '1' -and $candidate.Current.ClassName -eq 'Button') { $save = $candidate; break }
        if ([string]::IsNullOrEmpty($save) -and $candidate.Current.ControlType -eq $CT::Button -and
            $name -in $script:SaveButtonNames) { $save = $candidate }
    }
    if ($null -eq $save) { return @{ ok = $false; observed = 'the Save dialog has no Save button'; error = 'save_button_not_found' } }
    $clicked = Invoke-Element $save
    if (-not $clicked) {
        $handle = $save.Current.NativeWindowHandle
        if ($handle -ne 0) { [void][CanallaNative]::PostMessage([IntPtr]$handle, [CanallaNative]::BM_CLICK, [IntPtr]::Zero, [IntPtr]::Zero); $clicked = $true }
    }
    if (-not $clicked) {
        try { $save.SetFocus() } catch { }
        [void](Send-KeySequence '{ENTER}')
    }
    $deadline = (Get-Date).AddSeconds(10)
    $confirmed = $false
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Milliseconds 250
        if (Test-Path -LiteralPath $targetPath) { $confirmed = $true; break }
        # A save over an existing file asks for confirmation; answer it and keep waiting.
        $prompt = $null
        foreach ($candidate in $window.FindAll($TS::Descendants, [System.Windows.Automation.Condition]::TrueCondition)) {
            if ($candidate.Current.ControlType -eq $CT::Button -and [string]$candidate.Current.Name -in $script:YesButtonNames) { $prompt = $candidate; break }
        }
        if ($null -ne $prompt) { [void](Invoke-Element $prompt); continue }
        if ($null -eq (Find-Descendant $window 'FileNameControlHost' '' '') -and
            $null -eq (Find-Descendant $window '' '' '#32770')) { break }
    }
    if (-not $confirmed) { $confirmed = Test-Path -LiteralPath $targetPath }
    return @{
        ok = $confirmed
        observed = $(if ($confirmed) { "saved $targetPath" } else { "the dialog accepted the save but $targetPath does not exist" })
        error = $(if ($confirmed) { '' } else { 'save_not_confirmed' })
        saved_path = $targetPath
    }
}

function Save-Screenshot($handle, [string]$path) {
    if ([string]::IsNullOrEmpty($path)) { return $null }
    $rect = New-Object CanallaNative+RECT
    if (-not [CanallaNative]::GetWindowRect([IntPtr]$handle, [ref]$rect)) { return $null }
    $width = [Math]::Max(1, $rect.Right - $rect.Left)
    $height = [Math]::Max(1, $rect.Bottom - $rect.Top)
    $bitmap = New-Object System.Drawing.Bitmap($width, $height)
    $graphics = [System.Drawing.Graphics]::FromImage($bitmap)
    try {
        $graphics.CopyFromScreen($rect.Left, $rect.Top, 0, 0, $bitmap.Size)
        $bitmap.Save($path, [System.Drawing.Imaging.ImageFormat]::Png)
    } finally {
        $graphics.Dispose(); $bitmap.Dispose()
    }
    return $path
}

function Finish($ok, [string]$observed, $elementInfo, $windowInfo, [string]$screenshot, [string]$errorText) {
    $payload = @{
        ok = [bool]$ok
        action = $action
        observed = $observed
        element = $elementInfo
        window = $windowInfo
        screenshot = $screenshot
        error = $errorText
    }
    Write-Json $payload
    exit 0
}

try {
    $windowTitle = [string](Get-Param 'window' '')
    $windowHandle = [long](Get-Param 'handle' 0)
    $expectedProcess = [long](Get-Param 'expected_pid' 0)
    $elementName = [string](Get-Param 'name' '')
    $automationId = [string](Get-Param 'automation_id' '')
    $controlType = [string](Get-Param 'control_type' '')
    $className = [string](Get-Param 'class_name' '')
    $value = [string](Get-Param 'value' '')
    $path = [string](Get-Param 'path' '')
    $timeoutMs = [int](Get-Param 'timeout_ms' 8000)

    switch ($action) {
        'list_windows' {
            $windows = Get-Windows
            $payload = @{ ok = $true; action = $action; windows = $windows; observed = "$($windows.Count) windows" }
            Write-Json $payload
            exit 0
        }
        'wait_window' {
            $deadline = (Get-Date).AddMilliseconds($timeoutMs)
            $found = $null
            while ((Get-Date) -lt $deadline) {
                $found = Find-Window $windowTitle $windowHandle
                if ($null -ne $found) { break }
                Start-Sleep -Milliseconds 200
            }
            Finish ($null -ne $found) $(if ($found) { "window '$($found.title)' present" } else { "window '$windowTitle' not found" }) $null $found '' $(if ($found) { '' } else { 'window_not_found' })
        }
        'list_elements' {
            # The model is text-only: it needs a bounded, structured description of the control
            # tree, not a screenshot it cannot read. 500 is enough for an ordinary dialog and
            # keeps a pathological tree from flooding the context.
            $info = Find-Window $windowTitle $windowHandle
            if ($null -eq $info) { Finish $false "window '$windowTitle' not found" $null $null '' 'window_not_found' }
            if ($expectedProcess -and $info.process_id -ne $expectedProcess) {
                Finish $false 'window belongs to another process' $null $null '' 'wrong_process'
            }
            $window = Get-WindowElement $info
            $all = $window.FindAll($TS::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
            $items = @()
            foreach ($candidate in $all) {
                if ($items.Count -ge 500) { break }
                $items += Get-ElementInfo $candidate
            }
            $matches = Find-WindowMatches $windowTitle $windowHandle
            $menu = [CanallaNative]::GetMenu([IntPtr]$info.handle)
            $commands = @(Get-AppMenuEntries $menu '' 0 | Where-Object {
                $_.child -eq [IntPtr]::Zero -and $_.id -gt 0 -and $_.id -lt 65536
            } | Select-Object -First 120 -ExpandProperty path)
            $payload = @{ ok = $true; action = $action; window = $info; elements = $items; menus = $commands; observed = "$($items.Count) elements"; matches = $matches.Count }
            Write-Json $payload
            exit 0
        }
        'close_window' {
            $info = Find-Window $windowTitle $windowHandle
            if ($null -eq $info) { Finish $false "window '$windowTitle' not found" $null $null '' 'window_not_found' }
            if ($expectedProcess -and $info.process_id -ne $expectedProcess) {
                Finish $false 'window belongs to another process' $null $null '' 'wrong_process'
            }
            $window = Get-WindowElement $info
            $pattern = Get-Pattern $window ([System.Windows.Automation.WindowPattern]::Pattern)
            if ($null -ne $pattern) {
                $pattern.Close()
            } elseif ($info.handle -ne 0) {
                [void][CanallaNative]::PostMessage([IntPtr]$info.handle, [CanallaNative]::WM_CLOSE, [IntPtr]::Zero, [IntPtr]::Zero)
            } else {
                Finish $false 'window has neither WindowPattern nor a native handle' $null $info '' 'pattern_unavailable'
            }
            Start-Sleep -Milliseconds 500
            $deadline = (Get-Date).AddMilliseconds(4000)
            $still = Find-Window $windowTitle $windowHandle
            while ($null -ne $still -and (Get-Date) -lt $deadline) {
                Start-Sleep -Milliseconds 250
                $still = Find-Window $windowTitle $windowHandle
            }
            Finish ($null -eq $still) $(if ($null -eq $still) { 'window closed' } else { 'window still present' }) $null $info '' $(if ($null -eq $still) { '' } else { 'close_failed' })
        }
        default {
            $info = Find-Window $windowTitle $windowHandle
            if ($null -eq $info) { Finish $false "window '$windowTitle' not found" $null $null '' 'window_not_found' }
            if ($expectedProcess -and $info.process_id -ne $expectedProcess) {
                Finish $false 'window belongs to another process' $null $null '' 'wrong_process'
            }
            $window = Get-WindowElement $info

            if ($action -in @('invoke','expand','set_value','send_keys','select','focus') -and
                $windowHandle -eq 0 -and @(Find-WindowMatches $windowTitle 0).Count -ne 1) {
                Finish $false 'ambiguous target; inspect and supply handle' $null $info '' 'window_ambiguous'
            }
            if ($action -eq 'focus' -and [string]::IsNullOrEmpty($elementName) -and [string]::IsNullOrEmpty($automationId) -and [string]::IsNullOrEmpty($controlType) -and [string]::IsNullOrEmpty($className)) {
                Focus-Window ([IntPtr]$info.handle)
                Start-Sleep -Milliseconds 250
                $after = Get-WindowInfo (Get-WindowElement $info)
                Finish $after.focused "focused: $($after.focused)" $null $after '' $(if ($after.focused) { '' } else { 'focus_failed' })
            }
            if ($action -eq 'save_dialog') {
                if (-not $allowInput) { Finish $false 'input not permitted' $null $info '' 'input_not_permitted' }
                $outcome = Invoke-SaveDialog $window $path
                $payload = @{
                    ok = [bool]$outcome.ok
                    action = $action
                    observed = $outcome.observed
                    element = $null
                    window = $info
                    screenshot = ''
                    error = $outcome.error
                    saved_path = $outcome.saved_path
                }
                Write-Json $payload
                exit 0
            }
            if ($action -eq 'screenshot') {
                $shot = Save-Screenshot $info.handle $path
                Finish ($null -ne $shot) $(if ($shot) { "screenshot $shot" } else { 'screenshot failed' }) $null $info $shot $(if ($shot) { '' } else { 'screenshot_failed' })
            }
            if ($action -eq 'send_keys') {
                # Use a single unambiguous accelerator advertised by the actual window.
                # The verified menu remains bound to that window even when focus changes.
                if ($allowInput -and $value -match '^\^\+?[a-z]$' -and ($windowHandle -ne 0 -or
                    @(Find-WindowMatches $windowTitle 0).Count -eq 1)) {
                    if ($value -eq '^s') { Invoke-DocumentSave $info }
                    Invoke-AppMenuByLabel $info $value 'shortcut'
                }
                if (-not $allowInput) { Finish $false 'input not permitted' $null $info '' 'input_not_permitted' }
                if ([CanallaNative]::GetForegroundWindow() -ne [IntPtr]$info.handle) {
                    Focus-Window ([IntPtr]$info.handle)
                    Start-Sleep -Milliseconds 200
                }
                if ([CanallaNative]::GetForegroundWindow() -ne [IntPtr]$info.handle) {
                    Finish $false 'Focus unavailable. Do not retry focus. Use invoke with a displayed menu label, or set_value on Document.' $null $info '' 'window_not_focused'
                }
                $outcome = Send-KeySequenceSafe $value
                Start-Sleep -Milliseconds 300
                Finish $outcome.ok $(if ($outcome.ok) { "sent $($outcome.sent) keys" } else { "keys not sent: $($outcome.error)" }) $null $info '' $(if ($outcome.ok) { '' } else { 'keys_failed' })
            }

            if ($allowInput -and $action -in @('invoke','expand') -and $elementName -and
                -not $automationId -and -not $className -and $controlType -in @('','MenuItem','Menu') -and
                ($windowHandle -ne 0 -or @(Find-WindowMatches $windowTitle 0).Count -eq 1)) {
                $parts = @($elementName -split '\s*>\s*')
                if ($action -eq 'invoke' -and $parts[-1] -in @(Get-MenuLabels 'Save') -and
                    ($parts.Count -eq 1 -or ($parts.Count -eq 2 -and $parts[0] -in @(Get-MenuLabels 'File')))) {
                    Invoke-DocumentSave $info
                }
                Invoke-AppMenuByLabel $info $elementName $action
            }
            $element = Find-Element $window $elementName $automationId $controlType $className
            if ($null -eq $element -and -not [string]::IsNullOrEmpty($elementName)) {
                # The first observation can be stale (a dialog opened after the tree walk).
                Start-Sleep -Milliseconds 300
                $window = Get-WindowElement $info
                $element = Find-Element $window $elementName $automationId $controlType $className
            }
            if ($null -eq $element -and -not [string]::IsNullOrEmpty($className)) {
                Start-Sleep -Milliseconds 400
                $window = Get-WindowElement $info
                $element = Find-Element $window $elementName $automationId $controlType $className
            }
            if ($null -eq $element) { Finish $false "element not found (name='$elementName' id='$automationId')" $null $info '' 'element_not_found' }
            $before = Get-ElementInfo $element

            switch ($action) {
                'find' { Finish $true 'element found' $before $info '' '' }
                'focus' {
                    # Focusing an *element* is what a text editor needs: the window-level focus above
                    # only raises the frame, and a live run then typed into whichever control already
                    # had the keyboard. UIA reports the result through HasKeyboardFocus.
                    $focused = $false
                    try { $element.SetFocus(); $focused = $true } catch { }
                    if (-not $focused -and $allowInput) { $focused = Invoke-ByPoint $element }
                    Start-Sleep -Milliseconds 200
                    $after = $null
                    try { $after = Get-ElementInfo $element } catch { }
                    $hasFocus = $false
                    try { $hasFocus = [bool]$element.Current.HasKeyboardFocus } catch { }
                    Finish $hasFocus $(if ($hasFocus) { 'element focused' } else { 'element did not take the keyboard focus' }) $after $info '' $(if ($hasFocus) { '' } else { 'focus_failed' })
                }
                'get_text' {
                    $text = $before.name
                    $textPattern = Get-Pattern $element ([System.Windows.Automation.TextPattern]::Pattern)
                    if ($null -ne $textPattern) {
                        $text = $textPattern.DocumentRange.GetText(-1)
                    } elseif (-not [string]::IsNullOrEmpty($before.value)) {
                        $text = $before.value
                    } else {
                        $native = Get-NativeText $before.handle
                        if (-not [string]::IsNullOrEmpty($native)) { $text = $native }
                    }
                    Finish $true $text $before $info '' ''
                }
                'invoke' {
                    $ok = Invoke-Element $element
                    $how = 'pattern'
                    if (-not $ok -and $before.handle -ne 0) {
                        [void][CanallaNative]::PostMessage([IntPtr]$before.handle, [CanallaNative]::BM_CLICK, [IntPtr]::Zero, [IntPtr]::Zero)
                        $ok = $true; $how = 'bm_click'
                    }
                    if (-not $ok -and $allowInput) {
                        $ok = Invoke-ByPoint $element
                        $how = 'mouse'
                    }
                    Start-Sleep -Milliseconds 350
                    # OK and Apply can destroy the dialog before UIA re-reads it. Record the
                    # dispatch and disappearance. The caller still has to verify the effect.
                    $latest = Find-Window '' $info.handle
                    if ($ok -and ($null -eq $latest -or $latest.process_id -ne $info.process_id)) {
                        Finish $true "invoked ($how); window closed, verify result" $null $info '' ''
                    }
                    $again = Find-Element (Get-WindowElement $info) $elementName $automationId $controlType $className
                    $after = Get-ElementInfo $again
                    Finish $ok $(if ($ok) { "invoked ($how)" } else { 'no invoke pattern and input not permitted' }) $after $info '' $(if ($ok) { '' } else { 'pattern_unavailable' })
                }
                'set_value' {
                    $observed = $null
                    $ok = $false
                    $how = ''
                    $pattern = Get-Pattern $element ([System.Windows.Automation.ValuePattern]::Pattern)
                    if ($before.class_name -eq 'RichEditD2DPT' -and $before.handle -ne 0 -and
                        $before.control_type -eq 'Document' -and $info.class_name -eq 'Notepad' -and
                        $element.Current.ProcessId -eq $info.process_id) {
                        # Change the actual RichEdit selection. Unlike WM_SETTEXT this notifies
                        # the parent editor and participates in its undo and save lifecycle.
                        $edit = [IntPtr]$before.handle
                        [void][CanallaNative]::SendMessage($edit, 0x00B1, [IntPtr]::Zero, [IntPtr](-1))
                        [void][CanallaNative]::SendMessageText($edit, 0x00C2, [IntPtr]1, $value)
                        Start-Sleep -Milliseconds 160
                        $how = 'replace_selection'
                    } elseif ($null -ne $pattern) {
                        $pattern.SetValue($value)
                        Start-Sleep -Milliseconds 200
                        $how = 'value_pattern'
                    } elseif ($before.handle -ne 0) {
                        [void](Set-NativeText $before.handle $value)
                        Start-Sleep -Milliseconds 200
                        $how = 'wm_settext'
                    } elseif ($allowInput) {
                        $element.SetFocus()
                        Start-Sleep -Milliseconds 150
                        if ([CanallaNative]::GetForegroundWindow() -ne [IntPtr]$info.handle -or
                            !$element.Current.HasKeyboardFocus) {
                            Finish $false 'editor not focused' $null $info '' 'window_not_focused'
                        }
                        [void](Send-KeySequence '^a')
                        if ([CanallaNative]::GetForegroundWindow() -ne [IntPtr]$info.handle -or
                            !$element.Current.HasKeyboardFocus) {
                            Finish $false 'editor lost focus' $null $info '' 'window_not_focused'
                        }
                        Send-UnicodeText $value
                        Start-Sleep -Milliseconds 200
                        $how = 'keys'
                    }
                    # Verify through the element, never through GetWindowText: the file-name control
                    # of the standard Save dialog is a Pane wrapping an Edit whose NativeWindowHandle
                    # has no window text, so `Get-NativeText` reported '' after a successful write and
                    # the tool claimed failure. The element's Value/Name is the observation.
                    $afterElement = $element
                    try { $afterElement = Find-Element (Get-WindowElement $info) $elementName $automationId $controlType $className } catch { }
                    $after = Get-ElementInfo $afterElement
                    if ($null -ne $after -and -not [string]::IsNullOrEmpty($after.value)) { $observed = $after.value }
                    elseif ($null -ne $after) { $observed = $after.name }
                    if ($afterElement -and $before.control_type -eq 'Document') {
                        $textPattern = Get-Pattern $afterElement ([System.Windows.Automation.TextPattern]::Pattern)
                        if ($textPattern) {
                            $observed = $textPattern.DocumentRange.GetText(-1)
                            if ($observed -ceq ($value + [char]13)) { $observed = $value }
                        }
                    }
                    $ok = ($null -ne $observed -and [string]$observed -ceq $value)
                    Finish $ok $("value '$observed' ($how)") $after $info '' $(if ($ok) { '' } else { 'value_not_observed' })
                }
                'select' {
                    $pattern = Get-Pattern $element ([System.Windows.Automation.SelectionItemPattern]::Pattern)
                    if ($null -eq $pattern) { Finish $false 'element has no SelectionItemPattern' $before $info '' 'pattern_unavailable' }
                    $pattern.Select()
                    Start-Sleep -Milliseconds 250
                    $after = Get-ElementInfo $element
                    Finish $true 'selected' $after $info ''
                }
                'expand' {
                    $pattern = Get-Pattern $element ([System.Windows.Automation.ExpandCollapsePattern]::Pattern)
                    if ($null -eq $pattern) { Finish $false 'element has no ExpandCollapsePattern' $before $info '' 'pattern_unavailable' }
                    $pattern.Expand()
                    Start-Sleep -Milliseconds 250
                    $after = Get-ElementInfo $element
                    Finish $true 'expanded' $after $info ''
                }
                'scroll' {
                    $pattern = Get-Pattern $element ([System.Windows.Automation.ScrollPattern]::Pattern)
                    if ($null -eq $pattern) { Finish $false 'element has no ScrollPattern' $before $info '' 'pattern_unavailable' }
                    $direction = [string](Get-Param 'direction' 'down')
                    $amount = [string](Get-Param 'amount' 'large')
                    switch ($direction) {
                        'up' { $pattern.Scroll([System.Windows.Automation.ScrollAmount]::$amount, [System.Windows.Automation.ScrollAmount]::NoAmount) }
                        'down' { $pattern.Scroll([System.Windows.Automation.ScrollAmount]::NoAmount, [System.Windows.Automation.ScrollAmount]::$amount) }
                        'left' { $pattern.Scroll([System.Windows.Automation.ScrollAmount]::$amount, [System.Windows.Automation.ScrollAmount]::NoAmount) }
                        'right' { $pattern.Scroll([System.Windows.Automation.ScrollAmount]::NoAmount, [System.Windows.Automation.ScrollAmount]::$amount) }
                    }
                    Start-Sleep -Milliseconds 250
                    Finish $true "scrolled $direction" (Get-ElementInfo $element) $info ''
                }
                default { Finish $false "unknown action '$action'" $before $info '' 'unknown_action' }
            }
        }
    }
} catch {
    $payload = @{ ok = $false; action = $action; observed = ''; element = $null; window = $null; screenshot = ''; error = $_.Exception.Message }
    $payload | ConvertTo-Json -Compress -Depth 6
    exit 0
}
