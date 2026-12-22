# DÉVELOPPEMENT SEULEMENT (amovible) : lance en arrière-plan, sans fenêtre, la recopie automatique du jeton Claude Code
# de cette session Windows vers le worker IA (voir README.md du même dossier).
# Usage, depuis la racine du projet : powershell -ExecutionPolicy Bypass -File dev_tools\claude_token_sync\start_claude_token_sync.ps1
# Arrêt : le même script avec -Stop.
param([switch]$Stop)

$SyncScriptPath = Join-Path $PSScriptRoot "sync_claude_token_to_ai_worker.py"
$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$LogFilePath = Join-Path $ProjectRoot ".claude_token_sync\synchronisation.log"

function Get-RunningSyncProcesses {
    Get-CimInstance Win32_Process -Filter "Name = 'python.exe' OR Name = 'pythonw.exe' OR Name = 'py.exe'" |
        Where-Object { $_.CommandLine -like "*sync_claude_token_to_ai_worker.py*" }
}

if ($Stop) {
    $RunningProcesses = @(Get-RunningSyncProcesses)
    foreach ($RunningProcess in $RunningProcesses) { Stop-Process -Id $RunningProcess.ProcessId -Force -ErrorAction SilentlyContinue }
    Write-Host "Synchronisation du jeton arrêtée ($($RunningProcesses.Count) processus)."
    exit 0
}

if (Get-RunningSyncProcesses) {
    Write-Host "La synchronisation du jeton tourne déjà (journal : $LogFilePath)."
    exit 0
}

New-Item -ItemType Directory -Force (Split-Path $LogFilePath) | Out-Null
# pyw = Python Windows sans console (installé avec py, le lanceur de python.org).
Start-Process -FilePath "pyw" -WindowStyle Hidden -WorkingDirectory $ProjectRoot -ArgumentList @(
    "`"$SyncScriptPath`"", "--log-file", "`"$LogFilePath`""
)
Start-Sleep -Seconds 3
if (Get-RunningSyncProcesses) {
    Write-Host "Synchronisation du jeton démarrée. Journal : $LogFilePath"
    Get-Content $LogFilePath -Tail 3 -ErrorAction SilentlyContinue
} else {
    Write-Host "La synchronisation n'a pas démarré. La lancer au premier plan pour voir l'erreur :"
    Write-Host "  py `"$SyncScriptPath`""
    exit 1
}
