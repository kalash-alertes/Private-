# Recopie automatique du jeton Claude Code (développement seulement)

## À quoi ça sert

En développement, l'assistant IA (conteneur `ia_worker`) utilise le jeton de **ta** session Claude Code sous Windows.
Ce jeton expire au bout de quelques heures. Claude Code le renouvelle sous Windows, mais la copie du conteneur restait
périmée : il fallait la recopier à la main.

Avec ce mécanisme, plus rien à faire :

1. Le script Windows `sync_claude_token_to_ai_worker.py` copie le jeton et sa date d'expiration dans `.claude_token_sync/`
   (dossier du projet, ignoré par git), monté dans le conteneur.
2. Avant chaque réponse, le worker relit ce dossier. **Quand la date d'expiration est atteinte** (ou si Claude refuse le
   jeton), il dépose le signal `refresh_request` et attend quelques secondes.
3. Le script voit le signal, recopie le jeton à jour et efface le signal. Si le jeton de Windows a lui-même expiré, il
   lance une petite commande `claude -p` pour que Claude Code renouvelle sa session.

Pour recopier le jeton sans attendre : **Paramètres > Accès à Claude > Synchroniser la clé**.

Le jeton n'est jamais affiché ni écrit dans un journal.

## Mise en route

1. Dans le `.env` : `COMPOSE_FILE=docker-compose.yml:docker-compose.dev-claude-token-sync.yml`
2. `powershell -ExecutionPolicy Bypass -File dev_tools\claude_token_sync\start_claude_token_sync.ps1`
   (à relancer après chaque redémarrage du PC ; arrêt : même commande avec `-Stop`).
3. `wsl docker compose up -d ia_worker`

Journal du script : `.claude_token_sync\synchronisation.log`.

## Le retirer (production, ou fin du développement)

1. Arrêter le script (`-Stop`), supprimer la ligne `COMPOSE_FILE` du `.env`, puis `wsl docker compose up -d ia_worker`.
2. Supprimer ce dossier, `docker-compose.dev-claude-token-sync.yml`, `.claude_token_sync/`, la ligne de `.gitignore`
   et le bloc « DÉVELOPPEMENT (amovible) » de `start-dev.sh`.
3. Côté code (facultatif) : `backend/integrations/claude_code/development_token_file_source.py`, le réglage
   `claude_code_dev_token_sync_directory` (`ai_assistant_settings.py`) et la branche correspondante de
   `create_claude_client_from_settings` (`assistant_worker.py`). Sans le réglage, ce code n'est jamais utilisé.

En production, le worker utilise un jeton d'un an créé par `claude setup-token` (`CLAUDE_CODE_OAUTH_TOKEN`).
