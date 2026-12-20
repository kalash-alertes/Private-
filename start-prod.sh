#!/usr/bin/env sh
# Démarre Intelligentsia SOC en PRODUCTION : code figé dans l'image, pas de rechargement, redémarrage automatique.
# Usage : sh start-prod.sh
# Refuse de démarrer avec le mot de passe de base par défaut. Pour ouvrir l'interface aux autres postes du réseau,
# mettre FRONTEND_BIND_ADDRESS=0.0.0.0 dans le .env (lire d'abord docs/overview/running_the_application.md).
set -eu
cd "$(dirname "$0")"
# shellcheck source=scripts/start_common.sh
. scripts/start_common.sh

prepare_environment_file
refuse_default_database_password
warn_if_claude_code_token_missing
start_services "docker-compose.yml -f docker-compose.prod.yml"
print_service_addresses
