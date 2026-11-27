param([switch]$List)
Set-Location -LiteralPath $PSScriptRoot
$bridgePython = Join-Path $PSScriptRoot '.local\receptionist-venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $bridgePython)) {
    Write-Error 'Receptionist voice environment missing. See docs/receptionist.md.'
    exit 1
}
if ($List) {
    & $bridgePython -m src.receptionist.bluetooth_bridge --list
} else {
    & $bridgePython -m src.receptionist.bluetooth_bridge
}
exit $LASTEXITCODE
