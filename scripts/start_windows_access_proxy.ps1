# Démarre, en arrière-plan et sans fenêtre, le proxy qui rend l'interface accessible au navigateur Windows :
# http://127.0.0.1:8090 -> frontend dans WSL (voir scripts/windows_access_proxy.py pour le pourquoi).
# Usage, depuis la racine du projet : powershell -ExecutionPolicy Bypass -File scripts\start_windows_access_proxy.ps1
# Le proxy garde aussi WSL actif (ses canaux sont des sessions WSL) : les conteneurs ne s'arrêtent plus par inactivité.

$ProxyListenPort = 8090
$ProxyScriptPath = Join-Path $PSScriptRoot "windows_access_proxy.py"

if (Get-NetTCPConnection -LocalPort $ProxyListenPort -State Listen -ErrorAction SilentlyContinue) {
    Write-Host "Le port $ProxyListenPort est déjà utilisé : le proxy tourne sans doute déjà. Ouvrir http://127.0.0.1:$ProxyListenPort"
    exit 0
}

Start-Process -FilePath "py" -ArgumentList @("`"$ProxyScriptPath`"", "--listen-port", $ProxyListenPort) -WindowStyle Hidden
Start-Sleep -Seconds 3
if (Get-NetTCPConnection -LocalPort $ProxyListenPort -State Listen -ErrorAction SilentlyContinue) {
    Write-Host "Proxy démarré. Interface : http://127.0.0.1:$ProxyListenPort"
} else {
    Write-Host "Le proxy n'a pas démarré. Le lancer au premier plan pour voir l'erreur : py `"$ProxyScriptPath`""
    exit 1
}
