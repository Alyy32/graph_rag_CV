# Lance la plateforme : modèle local, interface, serveur, navigateur.
# Neo4j reste à démarrer à la main dans Neo4j Desktop : le script attend qu'il réponde.
#
#   double-clic sur lancer.bat      (ou : powershell -ExecutionPolicy Bypass -File lancer.ps1)
#   lancer.bat -Port 8001           (autre port)
#   lancer.bat -Rebuild             (recompiler l'interface)
param(
    [int]$Port = 8000,
    [switch]$Rebuild
)
$ErrorActionPreference = 'Stop'
$Root = $PSScriptRoot
Set-Location $Root
$Host.UI.RawUI.WindowTitle = 'Orientation GraphRAG'

function Step($text) { Write-Host "`n> $text" -ForegroundColor Cyan }
function Ok($text) { Write-Host "  OK  $text" -ForegroundColor Green }
function Warn($text) { Write-Host "  !!  $text" -ForegroundColor Yellow }
function Fail($text) { Write-Host "  XX  $text" -ForegroundColor Red; Read-Host "`nAppuie sur Entrée pour fermer"; exit 1 }

function PortOpen([int]$p) {
    $client = New-Object Net.Sockets.TcpClient
    try { $client.Connect('127.0.0.1', $p); return $true } catch { return $false } finally { $client.Close() }
}

function Http([string]$url) {
    try { return Invoke-RestMethod -Uri $url -TimeoutSec 3 } catch { return $null }
}

Write-Host '==============================================' -ForegroundColor Cyan
Write-Host '  Orientation GraphRAG - lancement'            -ForegroundColor Cyan
Write-Host '==============================================' -ForegroundColor Cyan

# 1. Python ---------------------------------------------------------------
Step 'Environnement Python'
$Python = Join-Path $Root '.venv312\Scripts\python.exe'
if (-not (Test-Path $Python)) { Fail ".venv312 introuvable. Voir README.md, section Installation." }
Ok $Python

# 2. Neo4j (manuel) -------------------------------------------------------
Step 'Neo4j'
if (-not (PortOpen 7687)) {
    Warn 'Neo4j ne répond pas. Ouvre Neo4j Desktop et clique sur Start sur ta base.'
    Write-Host '      J''attends qu''il démarre (Ctrl+C pour abandonner)...' -NoNewline
    $waited = 0
    while (-not (PortOpen 7687)) {
        Start-Sleep -Seconds 3; $waited += 3
        Write-Host '.' -NoNewline
        if ($waited -ge 300) {
            Write-Host ''
            Warn 'Toujours rien après 5 minutes : je lance sans Neo4j (graphe de secours, pas d''entreprises).'
            break
        }
    }
    Write-Host ''
}
if (PortOpen 7687) { Ok 'Neo4j répond sur le port 7687' }

# 3. Modèle ---------------------------------------------------------------
# Sur ce PC (Ollama), ou hébergé ailleurs (Kaggle...) si .env donne REASONER_URL.
function EnvValue([string]$name) {
    $line = Get-Content (Join-Path $Root '.env') -ErrorAction SilentlyContinue | Where-Object { $_ -match "^$name=" } | Select-Object -First 1
    if ($line) { return ($line -split '=', 2)[1].Trim().Trim('"') } else { return '' }
}
$modelUrl = EnvValue 'REASONER_URL'
$modelName = EnvValue 'REASONER_MODEL'; if (-not $modelName) { $modelName = 'qwen3.5:9b' }
$modelKey = EnvValue 'REASONER_API_KEY'
$remote = $modelUrl -and ([uri]$modelUrl).Host -notin @('127.0.0.1', 'localhost')

if ($remote) {
    Step "Modèle distant ($modelName)"
    $headers = @{}; if ($modelKey) { $headers['Authorization'] = "Bearer $modelKey" }
    $tags = $null
    if ($modelUrl -match '/chat/completions/?$') {
        # un modèle hébergé au format OpenAI (NVIDIA, OpenRouter...) : on vérifie l'adresse et la clé
        $base = $modelUrl -replace '/chat/completions/?$', ''
        try { $tags = Invoke-RestMethod -Uri "$base/models" -Headers $headers -TimeoutSec 15 } catch { }
        if ($tags) { Ok "Le service répond et la clé est acceptée : $modelName" }
    } else {
        $root = $modelUrl -replace '/api/.*$', ''
        try { $tags = Invoke-RestMethod -Uri "$root/api/tags" -Headers $headers -TimeoutSec 15 } catch { }
        if ($tags) {
            $names = @($tags.models | ForEach-Object { $_.name })
            if ($names -contains $modelName) { Ok "Le modèle distant répond : $modelName" }
            else { Warn "Le serveur répond mais n'a pas $modelName (il a : $($names -join ', '))." }
        }
    }
    if (-not $tags) {
        Warn 'Le modèle distant ne répond pas : le notebook Kaggle est-il lancé, et l''adresse du .env à jour ?'
        Warn 'La déduction et le conseiller seront indisponibles tant qu''il ne répond pas.'
    }
} else {
    Step 'Modèle local (Ollama)'
    $tags = Http 'http://127.0.0.1:11434/api/tags'
    if (-not $tags) {
        $ollama = (Get-Command ollama -ErrorAction SilentlyContinue).Source
        $app = Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama app.exe'
        if (Test-Path $app) { Start-Process $app }
        elseif ($ollama) { Start-Process $ollama -ArgumentList 'serve' -WindowStyle Hidden }
        else { Warn 'Ollama n''est pas installé : la plateforme marchera sans déduction ni conseiller.' }
        for ($i = 0; $i -lt 20 -and -not $tags; $i++) { Start-Sleep -Seconds 1; $tags = Http 'http://127.0.0.1:11434/api/tags' }
    }
    if ($tags) {
        $names = @($tags.models | ForEach-Object { $_.name })
        if ($names -contains $modelName) { Ok "Ollama tourne, $modelName est là" }
        else { Warn "Ollama tourne mais $modelName manque : lance  ollama pull $modelName" }
    } else {
        Warn 'Ollama ne répond pas : déduction et conseiller indisponibles.'
    }
}

# 4. Interface Angular ----------------------------------------------------
Step 'Interface'
$built = Join-Path $Root 'frontend\dist\frontend\browser\index.html'
if ($Rebuild -or -not (Test-Path $built)) {
    if (-not (Get-Command npm -ErrorAction SilentlyContinue)) { Fail 'npm introuvable : installe Node.js 22 ou plus.' }
    if (-not (Test-Path (Join-Path $Root 'frontend\node_modules'))) {
        Write-Host '  Installation des dépendances (une seule fois)...'
        npm --prefix frontend ci
        if ($LASTEXITCODE -ne 0) { Fail 'npm ci a échoué.' }
    }
    Write-Host '  Compilation...'
    npm --prefix frontend run build
    if ($LASTEXITCODE -ne 0) { Fail 'La compilation de l''interface a échoué.' }
}
Ok 'Interface compilée'

# 5. Serveur --------------------------------------------------------------
Step 'Serveur'
$url = "http://127.0.0.1:$Port"
if (PortOpen $Port) {
    if (Http "$url/api/health") {
        Ok "La plateforme tourne déjà sur $url : j'ouvre le navigateur."
        Start-Process $url
        Read-Host "`nAppuie sur Entrée pour fermer cette fenêtre"
        exit 0
    }
    Fail "Le port $Port est pris par un autre programme. Relance avec : lancer.bat -Port 8001"
}

$server = Start-Process -FilePath $Python -ArgumentList '-m', 'backend', '--port', $Port -WorkingDirectory $Root -NoNewWindow -PassThru
Write-Host '  Démarrage (chargement des modèles : ~20 s)' -NoNewline
$ready = $false
for ($i = 0; $i -lt 120; $i++) {
    Start-Sleep -Seconds 1
    if ($server.HasExited) { Write-Host ''; Fail 'Le serveur s''est arrêté : lis le message au-dessus.' }
    $health = Http "$url/api/health"
    if ($health -and -not $health.loading) { $ready = $true; break }
    if ($i % 3 -eq 0) { Write-Host '.' -NoNewline }
}
Write-Host ''
if (-not $ready) { Warn 'Le serveur répond lentement ; j''ouvre quand même.' }

Ok "Plateforme prête : $url"
if ($health) {
    $graph = if ($health.graph.backend -eq 'neo4j') { 'Neo4j' } else { 'copie de secours (Neo4j éteint)' }
    $model = if ($health.model.available) { $health.model.name } else { 'indisponible' }
    Write-Host "      Graphe : $graph  |  Modèle : $model  |  $($health.graph.companies) entreprises"
}
Start-Process $url
Write-Host "`n  Laisse cette fenêtre ouverte. Ctrl+C ou fermer la fenêtre arrête la plateforme.`n" -ForegroundColor Cyan
try { Wait-Process -Id $server.Id } finally {
    if (-not $server.HasExited) { Stop-Process -Id $server.Id -Force }
}
