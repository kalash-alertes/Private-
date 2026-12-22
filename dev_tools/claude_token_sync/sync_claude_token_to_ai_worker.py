"""DÉVELOPPEMENT SEULEMENT (amovible) : recopie le jeton de la session Claude Code du développeur vers le worker IA.

À lancer avec le Python de WINDOWS (`start_claude_token_sync.ps1` le fait en arrière-plan). Boucle :

1. lit `%USERPROFILE%\\.claude\\.credentials.json` (jeton d'accès + date d'expiration, renouvelés par Claude Code) ;
2. écrit `token` et `expires_at` dans le dossier partagé `.claude_token_sync/` du projet, monté dans le conteneur
   ia_worker (docker-compose.dev-claude-token-sync.yml) :
   - au démarrage, et chaque fois que Claude Code a renouvelé le jeton sous Windows ;
   - quand le worker dépose le signal `refresh_request` (jeton expiré ou refusé : voir
     backend/integrations/claude_code/development_token_file_source.py) ;
3. si le jeton de Windows est lui-même expiré (Claude Code n'a pas tourné depuis), lance une fois une petite commande
   `claude -p` : Claude Code renouvelle alors sa session tout seul (au plus une fois toutes les 5 minutes).

Le jeton n'est jamais affiché ni écrit ailleurs que dans le dossier partagé (ignoré par git).
"""

import argparse
import json
import logging
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SYNC_DIRECTORY = PROJECT_ROOT / ".claude_token_sync"
DEFAULT_CREDENTIALS_PATH = Path.home() / ".claude" / ".credentials.json"
TOKEN_FILE_NAME = "token"
EXPIRATION_FILE_NAME = "expires_at"
REFRESH_REQUEST_FILE_NAME = "refresh_request"
POLL_INTERVAL_SECONDS = 2.0
MINIMUM_SECONDS_BETWEEN_CLAUDE_REFRESHES = 300
# Petite question, petit modèle : le but est seulement que Claude Code renouvelle sa session.
CLAUDE_REFRESH_COMMAND_ARGUMENTS = ["-p", "Réponds seulement OK.", "--model", "claude-haiku-5-5"]

logger = logging.getLogger("claude_token_sync")


def read_windows_credentials(credentials_path: Path) -> tuple[str, int] | None:
    """(jeton, expiration en millisecondes) de la session Claude Code de Windows, ou None si illisible."""
    try:
        oauth_section = json.loads(credentials_path.read_text(encoding="utf-8"))["claudeAiOauth"]
        return str(oauth_section["accessToken"]), int(oauth_section["expiresAt"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def write_atomically(target_path: Path, content: str) -> None:
    """Écrit d'un coup (fichier temporaire puis remplacement) : le worker ne lit jamais un jeton à moitié écrit."""
    temporary_path = target_path.with_name(target_path.name + ".tmp")
    temporary_path.write_text(content, encoding="utf-8")
    os.replace(temporary_path, target_path)


def format_expiration(expires_at_milliseconds: int) -> str:
    return datetime.fromtimestamp(expires_at_milliseconds / 1000).strftime("%d/%m %H:%M")


def ask_claude_code_to_renew_its_session() -> None:
    claude_command = shutil.which("claude")
    if claude_command is None:
        logger.warning("Jeton Windows expiré et commande « claude » introuvable : ouvrez Claude Code pour le renouveler.")
        return
    logger.info("Jeton Windows expiré : petite commande Claude Code pour renouveler la session.")
    try:
        subprocess.run(
            [claude_command, *CLAUDE_REFRESH_COMMAND_ARGUMENTS],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as command_error:
        logger.warning("Renouvellement par Claude Code impossible : %s", command_error)


def run_synchronization_loop(sync_directory: Path, credentials_path: Path) -> None:
    sync_directory.mkdir(parents=True, exist_ok=True)
    refresh_request_path = sync_directory / REFRESH_REQUEST_FILE_NAME
    last_written_token: str | None = None
    last_claude_refresh_at = 0.0
    logger.info("Synchronisation du jeton Claude Code vers %s (Ctrl+C pour arrêter).", sync_directory)
    while True:
        is_refresh_requested = refresh_request_path.exists()
        credentials = read_windows_credentials(credentials_path)
        if credentials is None:
            logger.warning("Session Claude Code introuvable (%s) : lancez « claude » puis /login.", credentials_path)
        else:
            token, expires_at = credentials
            is_windows_token_expired = time.time() >= expires_at / 1000
            if is_windows_token_expired and (is_refresh_requested or last_written_token is None):
                if time.monotonic() - last_claude_refresh_at >= MINIMUM_SECONDS_BETWEEN_CLAUDE_REFRESHES:
                    last_claude_refresh_at = time.monotonic()
                    ask_claude_code_to_renew_its_session()
                    continue  # relire tout de suite le jeton renouvelé
            if token != last_written_token or is_refresh_requested:
                write_atomically(sync_directory / EXPIRATION_FILE_NAME, str(expires_at))
                write_atomically(sync_directory / TOKEN_FILE_NAME, token)
                last_written_token = token
                refresh_request_path.unlink(missing_ok=True)
                logger.info(
                    "Jeton transmis au worker IA (%s, expire le %s).",
                    "à sa demande" if is_refresh_requested else "nouveau jeton",
                    format_expiration(expires_at),
                )
        time.sleep(POLL_INTERVAL_SECONDS)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sync-directory", type=Path, default=DEFAULT_SYNC_DIRECTORY)
    parser.add_argument("--credentials", type=Path, default=DEFAULT_CREDENTIALS_PATH)
    parser.add_argument("--log-file", type=Path, default=None)
    arguments = parser.parse_args()
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]
    if arguments.log_file:
        handlers.append(logging.FileHandler(arguments.log_file, encoding="utf-8"))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", handlers=handlers)
    try:
        run_synchronization_loop(arguments.sync_directory, arguments.credentials)
    except KeyboardInterrupt:
        logger.info("Synchronisation arrêtée.")


if __name__ == "__main__":
    main()
