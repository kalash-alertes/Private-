#!/usr/bin/env sh
# Fonctions partagées par start-dev.sh et start-prod.sh (à inclure avec « . », pas à lancer seul).
# Aucun secret n'est affiché : les mots de passe générés sont écrits uniquement dans le .env.

ENVIRONMENT_FILE=".env"

fail_with_message() {
    printf '\nERREUR : %s\n' "$1" >&2
    exit 1
}

read_environment_value() {
    # Dernière valeur de la variable $1 dans le .env (vide si absente).
    grep -E "^$1=" "$ENVIRONMENT_FILE" 2>/dev/null | tail -n 1 | cut -d= -f2- | tr -d '\r' || true
}

set_environment_value() {
    # Remplace la variable $1 par $2 dans le .env, ou l'ajoute à la fin.
    if grep -qE "^$1=" "$ENVIRONMENT_FILE"; then
        temporary_file="$(mktemp)"
        awk -v name="$1" -v value="$2" 'BEGIN { prefix = name "=" } index($0, prefix) == 1 { print prefix value; next } { print }' \
            "$ENVIRONMENT_FILE" > "$temporary_file"
        cat "$temporary_file" > "$ENVIRONMENT_FILE"
        rm -f "$temporary_file"
    else
        printf '%s=%s\n' "$1" "$2" >> "$ENVIRONMENT_FILE"
    fi
}

generate_random_password() {
    # 32 caractères alphanumériques (sans caractère spécial : sûr dans une URL de connexion PostgreSQL).
    LC_ALL=C tr -dc 'A-Za-z0-9' < /dev/urandom | head -c 32
}

prepare_environment_file() {
    command -v docker > /dev/null 2>&1 || fail_with_message "Docker est introuvable. Lancer ce script dans WSL (Ubuntu-SOC) ou sur un Linux avec Docker."
    docker info > /dev/null 2>&1 || fail_with_message "Docker ne répond pas. Démarrer le service : sudo systemctl start docker"
    if [ ! -f "$ENVIRONMENT_FILE" ]; then
        cp .env.example "$ENVIRONMENT_FILE"
        printf 'Fichier .env créé à partir de .env.example.\n'
    fi
    for password_variable in AI_DATABASE_READER_PASSWORD AI_DATABASE_WRITER_PASSWORD; do
        if [ -z "$(read_environment_value "$password_variable")" ]; then
            set_environment_value "$password_variable" "$(generate_random_password)"
            printf 'Mot de passe généré pour %s (écrit dans .env).\n' "$password_variable"
        fi
    done
}

refuse_default_database_password() {
    database_password="$(read_environment_value POSTGRES_PASSWORD)"
    if [ -z "$database_password" ] || [ "$database_password" = "change_me_locally" ]; then
        fail_with_message "POSTGRES_PASSWORD est vide ou vaut la valeur d'exemple. Choisir un mot de passe dans .env avant la production."
    fi
}

warn_if_claude_code_token_missing() {
    if [ -z "$(read_environment_value CLAUDE_CODE_OAUTH_TOKEN)" ]; then
        printf '\nATTENTION : CLAUDE_CODE_OAUTH_TOKEN est vide dans .env. L'\''application démarre, mais l'\''onglet « Assistant IA »\n'
        printf 'refusera les questions. Créer le jeton de l'\''abonnement avec « claude setup-token » puis le coller dans .env.\n\n'
    fi
}

start_services() {
    # $1 : fichier(s) compose, ex. « docker-compose.yml -f docker-compose.prod.yml ».
    # shellcheck disable=SC2086
    docker compose -f $1 up --build -d || fail_with_message "Le démarrage des conteneurs a échoué (docker compose logs pour le détail)."
    printf 'Attente des services'
    waited_seconds=0
    while [ "$waited_seconds" -lt 180 ]; do
        # shellcheck disable=SC2086
        unhealthy_count="$(docker compose -f $1 ps --format '{{.Health}}' | grep -cv '^healthy$' || true)"
        if [ "$unhealthy_count" = "0" ]; then
            printf ' prêts.\n'
            return 0
        fi
        printf '.'
        sleep 3
        waited_seconds=$((waited_seconds + 3))
    done
    printf '\n'
    # shellcheck disable=SC2086
    docker compose -f $1 ps
    fail_with_message "Certains services ne sont pas prêts après 3 minutes (voir ci-dessus, puis docker compose logs <service>)."
}

print_service_addresses() {
    frontend_port="$(read_environment_value FRONTEND_PORT)"
    frontend_bind_address="$(read_environment_value FRONTEND_BIND_ADDRESS)"
    printf '\nIntelligentsia SOC est démarré.\n'
    printf '  Interface : http://localhost:%s\n' "${frontend_port:-8001}"
    if [ "${frontend_bind_address:-127.0.0.1}" = "0.0.0.0" ]; then
        printf '  Depuis les autres postes : http://<adresse IP de ce serveur>:%s\n' "${frontend_port:-8001}"
    fi
    printf '  Depuis Windows (Docker dans WSL) : lancer scripts\\start_windows_access_proxy.ps1, puis http://127.0.0.1:8090\n'
    printf '  Assistant IA : menu Investigation > Assistant IA\n'
}
