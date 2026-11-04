# Stream Transcriber single-EXE builder.
# venv base = uv-managed CPython 3.12 (same interpreter line as the verified
# faster-whisper 1.2.1 + av 15.1.0 combo). ASCII-only on purpose: Korean literals
# in build scripts have historically been corrupted by the authoring channel.
$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
$PyExe = "C:\Users\User\AppData\Roaming\uv\python\cpython-3.12-windows-x86_64-none\python.exe"
$VenvPython = Join-Path $Root ".venv\Scripts\python.exe"

if (-not (Test-Path $VenvPython)) {
    & $PyExe -m venv (Join-Path $Root ".venv")
}
& $VenvPython -m pip install -q -U pip
& $VenvPython -m pip install -q -r (Join-Path $Root "requirements.txt")
& $VenvPython -m pip freeze | Out-File -Encoding utf8 (Join-Path $Root "requirements-lock.txt")

$PyInstaller = Join-Path $Root ".venv\Scripts\pyinstaller.exe"
& $PyInstaller --noconfirm --onefile --windowed --name StreamTranscriber `
    --collect-all faster_whisper `
    --collect-all ctranslate2 `
    --collect-all tokenizers `
    --collect-all av `
    --collect-all onnxruntime `
    (Join-Path $Root "gui_app.py")
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed: $LASTEXITCODE" }

$exe = Join-Path $Root "dist\StreamTranscriber.exe"
if (-not (Test-Path $exe)) { throw "EXE not found: $exe" }
Write-Output ("BUILD OK: {0} ({1} MB)" -f $exe, [math]::Round((Get-Item $exe).Length / 1MB, 1))
