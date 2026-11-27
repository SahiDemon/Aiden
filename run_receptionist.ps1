param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$ReceptionistArgs
)

Set-Location -LiteralPath $PSScriptRoot
$receptionistPython = Join-Path $PSScriptRoot '.local\receptionist-venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $receptionistPython)) {
    $receptionistPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
}
if (-not (Test-Path -LiteralPath $receptionistPython)) {
    $receptionistPython = Join-Path $PSScriptRoot 'venv\Scripts\python.exe'
}
if (-not (Test-Path -LiteralPath $receptionistPython)) {
    Write-Error 'Python environment missing. See docs/receptionist.md.'
    exit 1
}
& $receptionistPython -m src.receptionist @ReceptionistArgs
exit $LASTEXITCODE
