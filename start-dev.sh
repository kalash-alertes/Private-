#!/usr/bin/env sh
# Démarre Intelligentsia SOC en DÉVELOPPEMENT (code monté depuis ce dossier, rechargement automatique).
# Usage (dans WSL ou Linux, depuis n'importe où) : sh start-dev.sh
# Ce que fait le script : vérifie Docker, crée le .env s'il manque, génère les mots de passe des comptes PostgreSQL
# de l'assistant IA, construit l'image, démarre les 4 services, attend qu'ils répondent et affiche les adresses.
set -eu
cd "$(dirname "$0")"
# shellcheck source=scripts/start_common.sh
. scripts/start_common.sh

prepare_environment_file
warn_if_claude_code_token_missing
compose_files="docker-compose.yml"
# DÉVELOPPEMENT (amovible) : recopie automatique du jeton Claude Code, si elle est activée dans le .env
# (ligne COMPOSE_FILE, voir dev_tools/claude_token_sync/README.md). « -f » ci-dessous ignorerait sinon cette ligne.
if grep -q '^COMPOSE_FILE=.*docker-compose.dev-claude-token-sync.yml' .env 2>/dev/null; then
    compose_files="$compose_files -f docker-compose.dev-claude-token-sync.yml"
fi
start_services "$compose_files"
print_service_addresses
