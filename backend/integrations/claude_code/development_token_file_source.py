"""DÉVELOPPEMENT SEULEMENT (amovible) : jeton Claude Code lu dans un dossier partagé avec le poste Windows du développeur.

Pourquoi : en développement, le worker utilise le jeton d'accès de la session Claude Code du développeur (copié depuis
`%USERPROFILE%\\.claude\\.credentials.json`). Ce jeton expire au bout de quelques heures ; Claude Code le renouvelle
sous Windows, mais la copie du conteneur, elle, resterait périmée. Ici :

- le script Windows `dev_tools/claude_token_sync/sync_claude_token_to_ai_worker.py` écrit dans le dossier partagé
  `token` (le jeton) et `expires_at` (sa date d'expiration, millisecondes depuis 1970) ;
- avant chaque réponse, le worker relit ces fichiers. Si la date d'expiration est atteinte (ou si Claude a refusé le
  jeton), il dépose le signal `refresh_request` et attend quelques secondes que le script réécrive un jeton neuf.

Le dossier n'existe que si `CLAUDE_CODE_DEV_TOKEN_SYNC_DIRECTORY` est réglé (docker-compose.dev-claude-token-sync.yml).
En production : variable vide, cette classe n'est pas utilisée, le worker garde le jeton fixe de `claude setup-token`.
Retirer ce mécanisme : voir dev_tools/claude_token_sync/README.md.
Le jeton n'est jamais écrit dans les journaux.
"""

import logging
import time
from datetime import UTC, datetime
from pathlib import Path

logger = logging.getLogger(__name__)

TOKEN_FILE_NAME = "token"
EXPIRATION_FILE_NAME = "expires_at"
REFRESH_REQUEST_FILE_NAME = "refresh_request"
# Le jeton est considéré expiré un peu avant l'heure : une réponse peut durer plus d'une minute.
EXPIRATION_SAFETY_MARGIN_SECONDS = 120
REFRESH_WAIT_SECONDS = 20.0
REFRESH_POLL_INTERVAL_SECONDS = 0.5


class DevelopmentTokenFileSource:
    """Fournit le jeton courant ; demande au script Windows d'en copier un neuf quand il a expiré."""

    def __init__(
        self,
        sync_directory: Path,
        refresh_wait_seconds: float = REFRESH_WAIT_SECONDS,
        poll_interval_seconds: float = REFRESH_POLL_INTERVAL_SECONDS,
    ) -> None:
        self._sync_directory = sync_directory
        self._refresh_wait_seconds = refresh_wait_seconds
        self._poll_interval_seconds = poll_interval_seconds

    def read_token(self) -> str:
        """Jeton à utiliser pour la prochaine réponse. S'il est absent ou expiré : signal au script, puis courte attente.

        Retourne le meilleur jeton disponible (éventuellement vide ou expiré : Claude le refusera alors, et l'analyste
        verra « assistant non connecté »). Ne lève pas d'exception.
        """
        token, expires_at = self._read_token_files()
        if token and not self._is_expired(expires_at):
            return token
        self.request_refresh("jeton absent" if not token else "jeton expiré")
        refused_token = token
        deadline = time.monotonic() + self._refresh_wait_seconds
        while time.monotonic() < deadline:
            time.sleep(self._poll_interval_seconds)
            token, expires_at = self._read_token_files()
            # Le script écrit la date AVANT le jeton : entre les deux, on lirait la nouvelle date avec l'ancien jeton.
            if token and token != refused_token and not self._is_expired(expires_at):
                logger.info("Jeton Claude Code renouvelé par le script de synchronisation (développement).")
                return token
        logger.warning(
            "Aucun jeton Claude Code valide reçu : le script dev_tools/claude_token_sync tourne-t-il sous Windows ?"
        )
        return token

    def report_authentication_failure(self) -> None:
        """Claude a refusé le jeton avant son heure d'expiration (révoqué, remplacé) : demander une nouvelle copie."""
        self.request_refresh("jeton refusé par Claude")

    def synchronize_now(self) -> str | None:
        """Fait recopier le jeton même s'il est encore valide. Retourne la cause d'échec, ou None si c'est réussi.

        Le script Windows confirme en effaçant le signal, une fois le jeton écrit. Ne lève pas d'exception.
        """
        if not self.request_refresh("demande d'un administrateur"):
            return "Le dossier partagé avec le script de synchronisation n'est pas accessible."
        request_path = self._sync_directory / REFRESH_REQUEST_FILE_NAME
        deadline = time.monotonic() + self._refresh_wait_seconds
        while request_path.exists():
            if time.monotonic() >= deadline:
                return (
                    "Le script de synchronisation ne répond pas. Lancez-le sur le poste Windows : "
                    "dev_tools\\claude_token_sync\\start_claude_token_sync.ps1"
                )
            time.sleep(self._poll_interval_seconds)
        token, expires_at = self._read_token_files()
        if not token or self._is_expired(expires_at):
            return "La clé recopiée est expirée : ouvrez Claude Code sur le poste Windows, puis recommencez."
        return None

    def read_expiration(self) -> datetime | None:
        """Date d'expiration du jeton actuellement recopié, ou None si elle est inconnue."""
        _, expires_at = self._read_token_files()
        return datetime.fromtimestamp(expires_at / 1000, UTC) if expires_at is not None else None

    def request_refresh(self, reason: str) -> bool:
        """Dépose le signal lu par le script Windows (heure et motif, jamais le jeton). Faux si l'écriture échoue."""
        try:
            (self._sync_directory / REFRESH_REQUEST_FILE_NAME).write_text(
                f"{datetime.now(UTC).isoformat()} {reason}\n", encoding="utf-8"
            )
            logger.info("Demande de nouveau jeton Claude Code envoyée au script Windows (%s).", reason)
            return True
        except OSError as write_error:
            logger.warning("Signal de renouvellement du jeton impossible à écrire : %s", write_error)
            return False

    def _read_token_files(self) -> tuple[str, int | None]:
        try:
            token = (self._sync_directory / TOKEN_FILE_NAME).read_text(encoding="utf-8").strip()
        except OSError:
            return "", None
        try:
            expires_at = int((self._sync_directory / EXPIRATION_FILE_NAME).read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            expires_at = None
        return token, expires_at

    @staticmethod
    def _is_expired(expires_at_milliseconds: int | None) -> bool:
        if expires_at_milliseconds is None:
            return False  # Date inconnue : on tente ; un refus de Claude déclenchera le renouvellement.
        return time.time() >= expires_at_milliseconds / 1000 - EXPIRATION_SAFETY_MARGIN_SECONDS
