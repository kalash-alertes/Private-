# Démarre, en arrière-plan et sans fenêtre, le proxy de SORTIE du worker IA (solution TEMPORAIRE, poste Windows + WSL) :
# les requêtes de Claude Code (conteneur ia_worker) vers les serveurs de Claude partent de Windows au lieu du réseau de
# WSL, où des connexions se bloquent (voir scripts/windows_outbound_proxy.py pour le pourquoi).
# Usage, depuis la racine du projet : powershell -ExecutionPolicy Bypass -File scripts\start_windows_outbound_proxy.ps1
# Puis, dans le .env : AI_WORKER_HTTPS_PROXY=http://host.docker.internal:8094, et `wsl docker compose up -d ia_worker`.
# En production (Linux sans WSL) : ne pas lancer ce proxy et laisser AI_WORKER_HTTPS_PROXY vide.
param(
    [string]$WslDistribution = "Ubuntu-SOC",
    [int]$ListenPort = 8094
)

$ProxyScriptPath = Join-Path $PSScriptRoot "windows_outbound_proxy.py"

function Test-OutboundProxyIsListening {
    $ListeningSockets = wsl.exe -d $WslDistribution --exec sh -c "ss -ltn 'sport = :$ListenPort' | tail -n +2"
    return [bool]$ListeningSockets
}

if (Test-OutboundProxyIsListening) {
    Write-Host "Le proxy de sortie écoute déjà sur le port $ListenPort (dans WSL)."
    exit 0
}

# Python Windows qui ouvrira les connexions : son vrai chemin (pas l'alias WindowsApps), traduit pour WSL.
$WindowsPythonPath = (& py -c "import sys; print(sys.executable)").Trim()
if (-not $WindowsPythonPath) {
    Write-Host "Python Windows introuvable (commande py). L'installer depuis python.org."
    exit 1
}
$WindowsPythonPathSeenFromWsl = (wsl.exe -d $WslDistribution --exec wslpath -u "$WindowsPythonPath").Trim()
$ProxyScriptPathSeenFromWsl = (wsl.exe -d $WslDistribution --exec wslpath -u "$ProxyScriptPath").Trim()

Start-Process -FilePath "wsl.exe" -WindowStyle Hidden -ArgumentList @(
    "-d", $WslDistribution, "--exec", "python3", "`"$ProxyScriptPathSeenFromWsl`"",
    "--windows-python", "`"$WindowsPythonPathSeenFromWsl`"", "--listen-port", $ListenPort
)
Start-Sleep -Seconds 3
if (Test-OutboundProxyIsListening) {
    Write-Host "Proxy de sortie démarré : http://host.docker.internal:$ListenPort (vu des conteneurs)."
} else {
    Write-Host "Le proxy de sortie n'a pas démarré. Le lancer au premier plan pour voir l'erreur, dans WSL :"
    Write-Host "  python3 `"$ProxyScriptPathSeenFromWsl`" --windows-python `"$WindowsPythonPathSeenFromWsl`""
    exit 1
}
