param([int]$Port = 8766, [switch]$NoBrowser)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$taskPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $taskPython)) {
    $taskBundledPython = Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe'
    if (Test-Path -LiteralPath $taskBundledPython) { & $taskBundledPython -m venv (Join-Path $PSScriptRoot '.venv') }
    elseif (Get-Command py -ErrorAction SilentlyContinue) { & py -3 -m venv (Join-Path $PSScriptRoot '.venv') }
    elseif (Get-Command python -ErrorAction SilentlyContinue) { & python -m venv (Join-Path $PSScriptRoot '.venv') }
    else { throw 'Install Python 3.11 or newer, then run this launcher again.' }
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the Python environment.' }
}
$taskRequirements = Join-Path $PSScriptRoot 'requirements.txt'
$taskMarker = Join-Path $PSScriptRoot '.venv\requirements.sha256'
$taskHash = (Get-FileHash -LiteralPath $taskRequirements -Algorithm SHA256).Hash
if (-not (Test-Path -LiteralPath $taskMarker) -or (Get-Content -LiteralPath $taskMarker -Raw).Trim() -ne $taskHash) {
    & $taskPython -m pip install --disable-pip-version-check -r $taskRequirements
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed. Check your internet connection and try again.' }
    Set-Content -LiteralPath $taskMarker -Value $taskHash
}
if (-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'local_config.py'))) {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'local_config.example.py') -Destination (Join-Path $PSScriptRoot 'local_config.py')
}
$taskArgs = @((Join-Path $PSScriptRoot 'run.py'), '--port', $Port)
if ($NoBrowser) { $taskArgs += '--no-browser' }
& $taskPython @taskArgs
if ($LASTEXITCODE -ne 0) { throw 'The app stopped with an error. If the port is in use, launch with -Port 8767.' }
