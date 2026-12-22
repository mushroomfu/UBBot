[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$ScriptPath,

    [string[]]$ScriptArguments = @(),

    [string]$BashPath
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch { }

# Shared discovery: Find-GitBash returns a single string path (never an array),
# even when PATH holds multiple git.exe entries. See Find-GitBash.ps1 header.
. (Join-Path $PSScriptRoot 'Find-GitBash.ps1')

$repoRoot = $null
try {
    $toplevel = & git -C $PSScriptRoot rev-parse --show-toplevel 2>$null
    if ($LASTEXITCODE -eq 0 -and $toplevel) {
        $repoRoot = (@($toplevel)[0]).ToString().Trim()
    }
} catch {
    $repoRoot = $null
}
if (-not $repoRoot) {
    $repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
}

if ([IO.Path]::IsPathRooted($ScriptPath)) {
    $resolvedScript = Resolve-Path -LiteralPath $ScriptPath
} else {
    $candidate = Join-Path (Get-Location) $ScriptPath
    if (-not (Test-Path -LiteralPath $candidate)) {
        $candidate = Join-Path $repoRoot $ScriptPath
    }
    $resolvedScript = Resolve-Path -LiteralPath $candidate
}

if (-not $BashPath) {
    $BashPath = Find-GitBash
}

if (-not $BashPath -or -not (Test-Path -LiteralPath $BashPath)) {
    [Console]::Error.WriteLine("Git Bash was not found. Install Git for Windows or pass -BashPath.")
    exit 1
}

$windowsScript = $resolvedScript.Path
$bashScript = $windowsScript.Replace("\", "/")

$scriptContent = [IO.File]::ReadAllText($windowsScript)
if ($scriptContent.Contains("`r")) {
    [Console]::Error.WriteLine("ERROR: '$windowsScript' has CRLF (Windows) line endings.")
    [Console]::Error.WriteLine("Git Bash cannot execute it (bash reports `$'\r': command not found).")
    [Console]::Error.WriteLine("Convert the file to LF line endings (editor setting or dos2unix) and retry.")
    exit 1
}

Push-Location $repoRoot
$exitCode = 1
try {
    & $BashPath $bashScript @ScriptArguments
    $exitCode = $LASTEXITCODE
} finally {
    Pop-Location
}

if ($exitCode -ne 0) {
    [Console]::Error.WriteLine("Linux-target script failed with exit code $exitCode.")
}

exit $exitCode
