"""Réglages de l'assistant IA, lus depuis les variables d'environnement (modèle : .env.example, section ASSISTANT IA).

Deux publics :
- l'interface (frontend) lit les limites d'usage (quotas, budget) avant d'accepter une question ;
- le worker (`ia_worker`) lit la clé API et ses deux connexions dédiées (`AI_READER_DATABASE_URL`,
  `AI_WRITER_DATABASE_URL`). Il ne reçoit JAMAIS `DATABASE_URL` (compte propriétaire de la base).
"""

from functools import lru_cache

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ALLOWED_EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")


class AiAssistantSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Clé de la console Anthropic (https://platform.claude.com). Vide = assistant désactivé (le worker l'indique).
    # Une clé API est obligatoire dès que plusieurs personnes utilisent l'onglet (conditions d'Anthropic).
    anthropic_api_key: SecretStr | None = None
    # claude-opus-5-5 par défaut (le plus capable) ; claude-sonnet-5-5 coûte deux fois moins (2 $ / 10 $ par million
    # de jetons en entrée / sortie, contre 4 $ / 20 $).
    ai_assistant_model: str = "claude-opus-5-5"
    # Profondeur de réflexion : low, medium (défaut d'Opus 5.5), high, xhigh, max. Plus haut = plus lent et plus cher.
    ai_assistant_effort: str = "medium"
    ai_assistant_maximum_output_tokens: int = 16_000
    # Nombre maximal d'allers-retours « Claude lance des recherches » par réponse ; au dernier, il doit conclure.
    ai_assistant_maximum_search_rounds: int = 8
    # Réponses rédigées en même temps par le worker (les suivantes attendent leur tour).
    ai_assistant_concurrent_answers: int = 3
    # Garde-fous de coût, vérifiés par l'interface avant d'enregistrer une question. 0 = pas de limite.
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
    def has_anthropic_api_key(self) -> bool:
        return self.anthropic_api_key is not None and bool(self.anthropic_api_key.get_secret_value().strip())

    @property
    def readonly_views_schema_or_none(self) -> str | None:
        return self.ai_readonly_views_schema.strip() or None


@lru_cache
def get_ai_assistant_settings() -> AiAssistantSettings:
    """Retourne les réglages (lus une seule fois, puis mis en cache)."""
    return AiAssistantSettings()
