# Uruchamia interaktywny model syren na komputerze z Windows i Docker Desktop.
# Użycie: powershell -ExecutionPolicy Bypass -File .\uruchom.ps1 [-Port 8001] [-BezNMT]
param([int]$Port = 8001, [switch]$BezNMT)

Set-Location $PSScriptRoot
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch { }
$env:SOIA_PORT = $Port
$compose = @('compose', '-f', 'deploy/local.yml')

function Stop-WithMessage([string]$Text) { Write-Host "`n$Text" -ForegroundColor Red; exit 1 }
function Write-Step([string]$Text) { Write-Host "`n== $Text" -ForegroundColor Cyan }

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Stop-WithMessage 'Brak Dockera. Zainstaluj Docker Desktop i uruchom skrypt ponownie.'
}
docker version --format '{{.Server.Version}}' | Out-Null
if ($LASTEXITCODE -ne 0) { Stop-WithMessage 'Docker nie działa. Uruchom Docker Desktop i poczekaj, aż będzie gotowy.' }

if (-not (Test-Path 'data/live/0206-0261/meta.json')) {
    Stop-WithMessage 'Brak danych w data/live/0206-0261. Przygotuj je według docs/how-to/model-interaktywny-powiatu.md.'
}

Write-Step 'Budowanie obrazu (za pierwszym razem trwa najdłużej)'
docker @compose build
if ($LASTEXITCODE -ne 0) { Stop-WithMessage 'Budowanie nie powiodło się. Skopiuj komunikat powyżej.' }

$meta = Get-Content 'data/live/0206-0261/meta.json' -Raw -Encoding UTF8 | ConvertFrom-Json
if ($meta.terrain -eq 'NMT GUGiK') {
    Write-Step 'Teren: NMT GUGiK jest już w danych'
} elseif (-not $BezNMT) {
    Write-Step 'Próba dostępu do NMT GUGiK'
    $check = docker @compose run --rm app check
    $ok = $LASTEXITCODE -eq 0
    $check | Out-Host
    if ($ok -and (($check -join "`n") -match '"nmt": "ok"')) {
        Write-Step 'Pobieranie NMT i podmiana terenu'
        docker @compose run --rm app terrain
        $ok = $LASTEXITCODE -eq 0
    } else { $ok = $false }
    if (-not $ok) {
        Write-Host 'Teren nie został podmieniony. Aplikacja użyje Copernicus 30 m. Skopiuj komunikat powyżej.' -ForegroundColor Yellow
    }
}

Write-Step 'Uruchamianie aplikacji'
docker @compose up -d --force-recreate
if ($LASTEXITCODE -ne 0) { Stop-WithMessage "Nie udało się uruchomić. Jeśli port $Port jest zajęty, dodaj: -Port 8010" }
$url = "http://localhost:$Port"
$ready = $false
foreach ($i in 1..60) {
    try {
        Invoke-WebRequest "$url/api/health" -UseBasicParsing -TimeoutSec 3 | Out-Null
        $ready = $true
        break
    } catch { Start-Sleep -Seconds 2 }
}
if (-not $ready) {
    docker @compose logs --tail 30 app
    Stop-WithMessage 'Aplikacja nie odpowiada. Skopiuj komunikat powyżej.'
}
Write-Host "`nGotowe: $url" -ForegroundColor Green
Write-Host 'Zatrzymanie: docker compose -f deploy/local.yml down'
Start-Process $url
