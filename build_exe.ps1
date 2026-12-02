param(
    [string]$Version = ""
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not $Version) {
    $EnvUtil = Get-Content (Join-Path $PSScriptRoot "envutil.py") -Raw
    if ($EnvUtil -match 'APP_VERSION\s*=\s*"([^"]+)"') {
        $Version = $Matches[1]
    } else {
        $Version = "1.0.0"
    }
}

$Py = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
$Pip = Join-Path $PSScriptRoot ".venv\Scripts\pip.exe"
if (-not (Test-Path $Py)) {
    throw "Virtual environment (.venv) tidak ditemukan. Jalankan: python -m venv .venv"
}

& $Py -c "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('PyInstaller') else 1)"
if ($LASTEXITCODE -ne 0) {
    Write-Host "Menginstal PyInstaller ke .venv..."
    & $Py -m pip install pyinstaller
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

Write-Host "Membersihkan folder build/ dan dist/..."
Remove-Item -Recurse -Force -ErrorAction SilentlyContinue "build", "dist", "TelegramAutoReply.spec"

Write-Host "Membangun TelegramAutoReply.exe (--onedir)..."
& $Py -m PyInstaller `
    --noconfirm `
    --clean `
    --onedir `
    --windowed `
    --name "TelegramAutoReply" `
    --collect-data customtkinter `
    --collect-data pyrogram `
    --hidden-import login_gui `
    --hidden-import tgcrypto `
    gui.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$ReleaseDir = Join-Path $PSScriptRoot "dist\TelegramAutoReply"

# Pastikan rilis benar-benar bersih (blank slate): hanya template & contoh bawaan
Write-Host "Menyiapkan folder rilis blank-slate..."
Copy-Item ".env.example" (Join-Path $ReleaseDir ".env.example") -Force
Copy-Item "config.example.json" (Join-Path $ReleaseDir "config.example.json") -Force
Copy-Item "README.md" (Join-Path $ReleaseDir "README.md") -Force
Copy-Item "LICENSE" (Join-Path $ReleaseDir "LICENSE") -Force

$SkillsOut = Join-Path $ReleaseDir "skills"
New-Item -ItemType Directory -Force -Path $SkillsOut | Out-Null
if (Test-Path "skills\contoh-katalog.md") {
    Copy-Item "skills\contoh-katalog.md" (Join-Path $SkillsOut "contoh-katalog.md") -Force
}

# Hapus paksa jika ada file data/kredensial lokal yang tidak sengaja terbawa
$Forbidden = @(
    ".env", "config.json", "accounts.json", "account.json",
    "chats.db", "chats.db-wal", "chats.db-shm", "autoreply.log",
    "bot.pid", "bot.stop", "gui.pid", "sessions"
)
foreach ($item in $Forbidden) {
    $target = Join-Path $ReleaseDir $item
    if (Test-Path $target) {
        Remove-Item -Recurse -Force $target
    }
}
Get-ChildItem -Path $ReleaseDir -Filter "*.session*" -ErrorAction SilentlyContinue | Remove-Item -Force

$ZipName = "TelegramAutoReply-v$Version-windows-x64.zip"
$ZipPath = Join-Path $PSScriptRoot "dist\$ZipName"
Remove-Item -Force -ErrorAction SilentlyContinue $ZipPath
Write-Host "Membuat arsip rilis: $ZipPath"
Compress-Archive -Path "$ReleaseDir\*" -DestinationPath $ZipPath -Force

Write-Host ""
Write-Host "Selesai! Paket rilis bersih siap diupload ke GitHub Releases:"
Write-Host "  Folder : $ReleaseDir"
Write-Host "  ZIP    : $ZipPath"
