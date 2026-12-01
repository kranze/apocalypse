# Startet die wartende Claude-Code-Sitzung fuer den LLM-Kanal (#80). Interaktiv, offen lassen.
# Einmalig vorher: cd tools/channel; npm install
param([string]$Model = "sonnet")
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not (Test-Path (Join-Path $here "node_modules"))) {
    Write-Host "node_modules fehlt: erst 'npm install' in $here ausfuehren." -ForegroundColor Red
    exit 1
}
Set-Location (Join-Path $here "session")
Write-Host "Warnbildschirm: 'I am using this for local development' waehlen; MCP-Server 'wasteland' freigeben." -ForegroundColor Yellow
claude --model $Model --dangerously-load-development-channels server:wasteland
