"""Entrées et sorties de l'assistant IA (API JSON et pages). Les entrées venant du navigateur sont validées ici."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, computed_field

# Identifiant aléatoire du navigateur (cookie posé par l'interface) : lettres, chiffres et tirets seulement.
UserIdentifier = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9-]{8,64}$")]
DisplayName = Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)]


class AiQuestionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    identifiant_utilisateur: UserIdentifier
    # La longueur maximale réelle est un réglage (AI_ASSISTANT_MAXIMUM_QUESTION_LENGTH), vérifiée par le service.
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20_000)]
    nom_affiche: DisplayName | None = None
    # Absent : nouvelle conversation.
    conversation_id: UUID | None = None


class AiQuestionCreated(BaseModel):
    conversation_id: UUID
    question_message_id: UUID
    reponse_message_id: UUID


class AiToolCallRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    nom_outil: str
    libelle: str
    arguments: dict | None
    nombre_resultats: int
    duree_millisecondes: int
    message_erreur: str | None


class AiMessageRead(BaseModel):
    id: UUID
    numero_ordre: int
    role: str
    statut: str
    contenu: str
    message_erreur: str | None
    modele: str | None
    jetons_entree: int
    jetons_sortie: int
    references_verifiees: list[str]
    references_inconnues: list[str]
    recherches: list[AiToolCallRead] = Field(default_factory=list)
    created_at: datetime
    fin_traitement: datetime | None


class AiConversationSummaryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    titre: str
    created_at: datetime
    updated_at: datetime


class AiConversationRead(AiConversationSummaryRead):
    messages: list[AiMessageRead]


class AiMessageFragmentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    type: str
    contenu: str


class AiAnswerProgressRead(BaseModel):
    """Ce que l'interface relit à chaque tour de la diffusion : nouveaux fragments et, à la fin, la réponse complète."""

    message_id: UUID
    statut: str
    fragments: list[AiMessageFragmentRead]
    # Rempli seulement quand la réponse est terminée (ou en erreur).
    message_final: AiMessageRead | None = None


class AiAssistantStateRead(BaseModel):
    """État affiché en haut de l'onglet IA : l'analyste sait tout de suite si une question peut aboutir."""

    est_disponible: bool
    est_worker_actif: bool
    est_claude_code_configure: bool
    modele: str | None
    message: str
    questions_restantes_cette_heure: int | None
    budget_jetons_restant_aujourd_hui: int | None


# Test de connexion : un message court suffit, et chaque test consomme le quota de l'abonnement.
MAXIMUM_CONNECTION_TEST_MESSAGE_LENGTH = 1_000


class ConnectionTestCreate(BaseModel):
    """Test demandé par un administrateur ; sans message, la question par défaut est envoyée."""

    model_config = ConfigDict(extra="forbid")

    message: (
        Annotated[
            str,
            StringConstraints(strip_whitespace=True, min_length=1, max_length=MAXIMUM_CONNECTION_TEST_MESSAGE_LENGTH),
        ]
        | None
    ) = None


class AiConnectionRequestRead(BaseModel):
    """Demande de test ou de copie du jeton, avec son résultat une fois `statut` à termine ou erreur."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    type: str
    statut: str
    message: str | None
    reponse: str | None
    message_erreur: str | None
    modele: str | None
    debut_traitement: datetime | None
    fin_traitement: datetime | None

    @computed_field
    @property
    def duree_millisecondes(self) -> int | None:
        if self.debut_traitement is None or self.fin_traitement is None:
            return None
        return int((self.fin_traitement - self.debut_traitement).total_seconds() * 1000)


class ClaudeAccessStateRead(BaseModel):
    """État affiché sur la page Paramètres > Accès à Claude."""

    est_worker_actif: bool
    est_claude_code_configure: bool
    modele: str | None
    cle_synchronisable: bool
    expiration_cle: datetime | None
