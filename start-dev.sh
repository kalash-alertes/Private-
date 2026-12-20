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
start_services "docker-compose.yml"
print_service_addresses
