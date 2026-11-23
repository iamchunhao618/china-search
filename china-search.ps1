# Source-checkout launcher; avoid WindowsApps aliases and unregistered py.exe.
$chinaPythonCandidates = @(
    $env:CHINA_SEARCH_PYTHON
    $env:CODEX_PRIMARY_RUNTIME_PYTHON
)
$chinaLocalBases = @($env:LOCALAPPDATA)
if ($env:LOCALAPPDATA -match '^(.*\\AppData\\Local)\\Packages\\sandbox\.[^\\]+\\AC$') {
    $chinaLocalBases += $Matches[1]
}
foreach ($chinaLocalBase in $chinaLocalBases) {
    if ($chinaLocalBase) {
        $chinaPythonInstallRoot = Join-Path $chinaLocalBase 'Programs\Python'
        $chinaPythonCandidates += @(Get-ChildItem -LiteralPath $chinaPythonInstallRoot -Directory -ErrorAction SilentlyContinue |
            Sort-Object Name -Descending | ForEach-Object { Join-Path $_.FullName 'python.exe' })
    }
}
$chinaPythonCandidates += @(Get-Command python.exe, python3.exe -ErrorAction SilentlyContinue |
    Where-Object { $_.Source -notmatch '\\WindowsApps\\' } |
    Select-Object -ExpandProperty Source)
$chinaPython = $null
foreach ($chinaCandidate in $chinaPythonCandidates) {
    if ($chinaCandidate -and (Test-Path -LiteralPath $chinaCandidate -PathType Leaf)) {
        & $chinaCandidate -c 'import sys; raise SystemExit(0 if sys.version_info >= (3,11) else 1)' 2>$null
        if ($LASTEXITCODE -eq 0) { $chinaPython = $chinaCandidate; break }
    }
}
if (-not $chinaPython) {
    Write-Error 'Python 3.11+ was not found. Install Python or use the full path to python.exe to run scripts/china_search.py.'
    exit 3
}
& $chinaPython -X utf8 (Join-Path $PSScriptRoot 'scripts\china_search.py') @args
exit $LASTEXITCODE
