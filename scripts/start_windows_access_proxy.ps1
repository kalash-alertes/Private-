# Démarre, en arrière-plan et sans fenêtre, le proxy qui rend l'interface accessible au navigateur Windows :
# http://127.0.0.1:8090 -> frontend dans WSL (voir scripts/windows_access_proxy.py pour le pourquoi).
# Usage, depuis la racine du projet : powershell -ExecutionPolicy Bypass -File scripts\start_windows_access_proxy.ps1
# Le proxy garde aussi WSL actif (ses canaux sont des sessions WSL) : les conteneurs ne s'arrêtent plus par inactivité.
#
# -ExposeOnNetwork : ouvre aussi l'interface aux AUTRES postes du réseau (ex. onglet Assistant IA partagé).
#   À lancer en administrateur la première fois (règle de pare-feu). L'application n'a pas encore de comptes :
#   -AllowedRemoteAddresses limite les postes autorisés (ex. "192.168.1.0/24" ou "192.168.1.20,192.168.1.21").
param(
    [switch]$ExposeOnNetwork,
    [string]$AllowedRemoteAddresses = "LocalSubnet"
)

$ProxyListenPort = 8090
$ProxyScriptPath = Join-Path $PSScriptRoot "windows_access_proxy.py"

if (Get-NetTCPConnection -LocalPort $ProxyListenPort -State Listen -ErrorAction SilentlyContinue) {
    Write-Host "Le port $ProxyListenPort est déjà utilisé : le proxy tourne sans doute déjà. Ouvrir http://127.0.0.1:$ProxyListenPort"
    exit 0
}

$ProxyArguments = @("`"$ProxyScriptPath`"", "--listen-port", $ProxyListenPort)
if ($ExposeOnNetwork) {
    $ProxyArguments += @("--listen-address", "0.0.0.0")
    $FirewallRuleName = "Intelligentsia SOC - interface ($ProxyListenPort)"
    if (-not (Get-NetFirewallRule -DisplayName $FirewallRuleName -ErrorAction SilentlyContinue)) {
        try {
            New-NetFirewallRule -DisplayName $FirewallRuleName -Direction Inbound -Protocol TCP -LocalPort $ProxyListenPort `
                -RemoteAddress ($AllowedRemoteAddresses -split ",") -Action Allow -Profile Private,Domain -ErrorAction Stop | Out-Null
            Write-Host "Règle de pare-feu créée : port $ProxyListenPort ouvert à $AllowedRemoteAddresses (réseaux privés)."
        } catch {
            Write-Host "Impossible de créer la règle de pare-feu (relancer PowerShell en administrateur)."
            exit 1
        }
    }
}
Start-Process -FilePath "py" -ArgumentList $ProxyArguments -WindowStyle Hidden
Start-Sleep -Seconds 3
if (Get-NetTCPConnection -LocalPort $ProxyListenPort -State Listen -ErrorAction SilentlyContinue) {
    Write-Host "Proxy démarré. Interface : http://127.0.0.1:$ProxyListenPort"
    if ($ExposeOnNetwork) {
        $LocalAddresses = (Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254.*" -and $_.InterfaceAlias -notlike "vEthernet*" }).IPAddress
        foreach ($LocalAddress in $LocalAddresses) { Write-Host "Depuis un autre poste : http://${LocalAddress}:$ProxyListenPort" }
    }
} else {
    Write-Host "Le proxy n'a pas démarré. Le lancer au premier plan pour voir l'erreur : py `"$ProxyScriptPath`""
    exit 1
}
