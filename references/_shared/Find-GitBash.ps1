# Shared Git Bash discovery for Windows hosts.
#
# Dot-source this file from any script that needs bash.exe:
#   . (Join-Path $PSScriptRoot 'Find-GitBash.ps1')          # same directory
#   . (Join-Path $PSScriptRoot '..\..\references\_shared\Find-GitBash.ps1')
#
# Contract: Find-GitBash returns a SINGLE string path to bash.exe, or $null.
# It must never return an array: on hosts where PATH contains more than one
# git.exe (e.g. both <Git>\cmd and <Git>\bin), Get-Command returns multiple
# ApplicationCommandInfo objects, and a leaked array coerces into a
# space-joined string under [string] parameters, breaking Test-Path and
# call-operator probes downstream. All discovery results are wrapped in @()
# and iterated individually; every returned value is a scalar string.

if (-not (Test-Path -LiteralPath Function:\Find-GitBash -ErrorAction SilentlyContinue)) {
    function Find-GitBash {
        # Explicit override is shared by host checks and all runner entrypoints.
        if ($env:UB_GIT_BASH -and (Test-Path -LiteralPath $env:UB_GIT_BASH -PathType Leaf)) {
            return "$env:UB_GIT_BASH"
        }
        # Strategy 1: derive the Git install root from git.exe on PATH.
        $gitCommands = @(Get-Command git, git.exe -CommandType Application -ErrorAction SilentlyContinue)
        foreach ($gitCommand in $gitCommands) {
            if (-not $gitCommand) { continue }
            $source = "$($gitCommand.Source)"
            if (-not $source) { continue }
            # <root>\cmd\git.exe or <root>\bin\git.exe -> <root>
            $gitRoot = Split-Path -Parent (Split-Path -Parent $source)
            if (-not $gitRoot) { continue }
            foreach ($relative in 'bin\bash.exe', 'usr\bin\bash.exe') {
                $candidate = Join-Path $gitRoot $relative
                if (Test-Path -LiteralPath $candidate) {
                    return "$candidate"
                }
            }
        }

        # Strategy 2: well-known install roots.
        $roots = @()
        if ($env:ProgramFiles) { $roots += $env:ProgramFiles }
        if (${env:ProgramFiles(x86)}) { $roots += ${env:ProgramFiles(x86)} }
        if ($env:LOCALAPPDATA) { $roots += (Join-Path $env:LOCALAPPDATA 'Programs') }
        foreach ($root in $roots) {
            foreach ($relative in 'Git\bin\bash.exe', 'Git\usr\bin\bash.exe') {
                $candidate = Join-Path $root $relative
                if (Test-Path -LiteralPath $candidate) {
                    return "$candidate"
                }
            }
        }

        # Strategy 3: bash on PATH, excluding the WSL stub under System32.
        $pathCandidates = @(Get-Command bash.exe, bash -CommandType Application -ErrorAction SilentlyContinue)
        foreach ($pathCandidate in $pathCandidates) {
            if (-not $pathCandidate) { continue }
            $source = "$($pathCandidate.Source)"
            if (-not $source) { continue }
            if ($env:SystemRoot -and $source.StartsWith($env:SystemRoot, [StringComparison]::OrdinalIgnoreCase)) { continue }
            if (Test-Path -LiteralPath $source) {
                return $source
            }
        }

        return $null
    }
}
