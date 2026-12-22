"""Réglages de l'assistant IA, lus depuis les variables d'environnement (modèle : .env.example, section ASSISTANT IA).

Deux publics :
- l'interface (frontend) lit les limites d'usage (quotas, budget) avant d'accepter une question ;
- le worker (`ia_worker`) lit le jeton Claude Code et ses deux connexions dédiées (`AI_READER_DATABASE_URL`,
  `AI_WRITER_DATABASE_URL`). Il ne reçoit JAMAIS `DATABASE_URL` (compte propriétaire de la base).
"""

from functools import lru_cache

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Niveaux acceptés par Claude Code (SDK Claude Agent).
ALLOWED_EFFORT_LEVELS = ("low", "medium", "high", "max")


class AiAssistantSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Jeton longue durée de l'abonnement Claude, créé par « claude setup-token » (voir docs/overview/ai_assistant.md).
    # Aucune clé API : Claude Code répond avec l'abonnement. Vide = assistant désactivé (le worker l'indique).
    claude_code_oauth_token: SecretStr | None = None
    # DÉVELOPPEMENT SEULEMENT : dossier partagé avec le script Windows qui recopie le jeton de la session Claude Code du
    # développeur à chaque expiration (dev_tools/claude_token_sync). Vide en production : le jeton fixe ci-dessus sert.
    claude_code_dev_token_sync_directory: str = ""
    # claude-opus-5-5 par défaut (le plus capable) ; claude-sonnet-5-5 consomme moins le quota de l'abonnement.
    ai_assistant_model: str = "claude-opus-5-5"
    # Profondeur de réflexion : low, medium (défaut), high, max. Plus haut = plus lent, consomme plus de quota.
    ai_assistant_effort: str = "medium"
    # Nombre maximal de recherches enchaînées par réponse (tours de Claude Code au-delà : réponse arrêtée).
    ai_assistant_maximum_search_rounds: int = 8
    # Réponses rédigées en même temps par le worker (les suivantes attendent leur tour).
    ai_assistant_concurrent_answers: int = 3
    # Garde-fous d'usage (quota de l'abonnement partagé par l'équipe), vérifiés par l'interface avant d'enregistrer une question. 0 = pas de limite.
    ai_assistant_questions_per_hour_per_user: int = 30
    ai_assistant_daily_token_budget: int = 3_000_000
    ai_assistant_maximum_question_length: int = 4_000
    # Au-delà, l'analyste doit ouvrir une nouvelle conversation : tout l'historique est renvoyé à chaque question.
    ai_assistant_maximum_questions_per_conversation: int = 20

    # Connexions du worker (rôles créés par la migration 0005, mots de passe posés au démarrage du backend).
    ai_reader_database_url: str = ""
    ai_writer_database_url: str = ""
    # Schéma des vues lisibles par Claude. Vide = tables de base (tests sur SQLite, sans schéma ni rôles).
    ai_readonly_views_schema: str = "ia_lecture"

    @field_validator("ai_assistant_effort")
    @classmethod
    def check_effort_level_is_known(cls, effort_level: str) -> str:
        """Refuse au démarrage une valeur inconnue plutôt qu'à la première question (400 de l'API)."""
        normalized_effort_level = effort_level.strip().lower()
        if normalized_effort_level not in ALLOWED_EFFORT_LEVELS:
            raise ValueError(f"AI_ASSISTANT_EFFORT doit valoir {', '.join(ALLOWED_EFFORT_LEVELS)}")
        return normalized_effort_level

    @property
    def has_claude_code_oauth_token(self) -> bool:
        return self.claude_code_oauth_token is not None and bool(self.claude_code_oauth_token.get_secret_value().strip())

    @property
    def uses_development_token_sync(self) -> bool:
        return bool(self.claude_code_dev_token_sync_directory.strip())

    @property
    def readonly_views_schema_or_none(self) -> str | None:
        return self.ai_readonly_views_schema.strip() or None


@lru_cache
def get_ai_assistant_settings() -> AiAssistantSettings:
    """Retourne les réglages (lus une seule fois, puis mis en cache)."""
    return AiAssistantSettings()
