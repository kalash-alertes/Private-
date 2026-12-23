"""Tables de l'assistant IA : conversations, messages, fragments diffusés en direct, recherches, demandes de connexion.

Fonctionnement (voir docs/technical/ai_assistant.md) : l'interface enregistre la question de l'analyste et une réponse
« en attente » ; le service `ia_worker` (conteneur séparé) la prend, interroge Claude et écrit la réponse au fil de
l'eau dans `ia_fragments_message` ; l'interface relit ces fragments et les pousse au navigateur. La base sert donc de
file d'attente et de canal de diffusion entre l'interface et le worker, qui ne se parlent jamais directement.

Le worker se connecte avec le rôle PostgreSQL `soc_ia_redacteur` (migration 0005) : il ne peut écrire QUE dans ces
tables. Les recherches de Claude passent par un autre rôle, `soc_ia_lecteur`, en lecture seule sur des vues choisies.
"""

from datetime import datetime
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.criticality import build_allowed_values_sql_list
from backend.core.database import DatabaseModelBase, JsonDocumentColumnType, TimestampWithTimezoneColumnType

# BIGINT auto-incrémenté sur PostgreSQL ; SQLite n'auto-incrémente que INTEGER PRIMARY KEY (tests).
AutoIncrementedFragmentIdentifierType = BigInteger().with_variant(Integer(), "sqlite")


class AiMessageRole(StrEnum):
    ANALYST = "analyste"
    ASSISTANT = "assistant"


class AiMessageStatus(StrEnum):
    # Une question de l'analyste est directement « terminée » ; seule la réponse de l'assistant passe par la file.
    WAITING = "en_attente"
    IN_PROGRESS = "en_cours"
    DONE = "termine"
    FAILED = "erreur"


FINISHED_AI_MESSAGE_STATUSES = frozenset({AiMessageStatus.DONE, AiMessageStatus.FAILED})


class AiConnectionRequestType(StrEnum):
    """Ce qu'un administrateur peut demander au worker depuis Paramètres > Accès à Claude."""

    CONNECTION_TEST = "test_connexion"
    TOKEN_SYNCHRONIZATION = "synchronisation_cle"


class AiMessageFragmentType(StrEnum):
    # Morceau du texte de la réponse, à ajouter à la suite des précédents.
    TEXT = "texte"
    # Recherche lancée par Claude dans la base (libellé lisible : « Recherche des logs… »).
    SEARCH = "recherche"
    # Information d'avancement (« Claude analyse les résultats… ») : affichée puis remplacée.
    PROGRESS = "etat"


class AiConversation(DatabaseModelBase):
    __tablename__ = "ia_conversations"
    __table_args__ = (
        CheckConstraint("identifiant_utilisateur <> ''", name="identifiant_utilisateur_not_blank"),
        CheckConstraint("titre <> ''", name="titre_not_blank"),
        Index("ix_ia_conversations_identifiant_utilisateur_updated_at", "identifiant_utilisateur", "updated_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    # Pas encore d'authentification : identifiant aléatoire du navigateur (cookie). Chaque poste ne voit que ses
    # conversations. À remplacer par l'utilisateur connecté quand l'authentification existera.
    identifiant_utilisateur: Mapped[str] = mapped_column(String(64))
    # Nom saisi par l'analyste (facultatif), repris dans le journal d'audit.
    nom_affiche: Mapped[str | None] = mapped_column(String(120))
    titre: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(TimestampWithTimezoneColumnType, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        TimestampWithTimezoneColumnType, server_default=func.now(), onupdate=func.now()
    )


class AiMessage(DatabaseModelBase):
    __tablename__ = "ia_messages"
    __table_args__ = (
        CheckConstraint(f"role IN ({build_allowed_values_sql_list(AiMessageRole)})", name="role_allowed_values"),
        CheckConstraint(f"statut IN ({build_allowed_values_sql_list(AiMessageStatus)})", name="statut_allowed_values"),
        # Une réponse terminée ou en erreur a toujours une date de fin.
        CheckConstraint(
            "statut NOT IN ('termine', 'erreur') OR fin_traitement IS NOT NULL", name="fin_traitement_set_when_finished"
        ),
        CheckConstraint("numero_ordre >= 1", name="numero_ordre_positive"),
        CheckConstraint("jetons_entree >= 0 AND jetons_sortie >= 0", name="jetons_not_negative"),
        UniqueConstraint("conversation_id", "numero_ordre", name="uq_ia_messages_conversation_id_numero_ordre"),
        # File d'attente du worker : réponses en attente, les plus anciennes d'abord.
        Index("ix_ia_messages_statut_created_at", "statut", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    conversation_id: Mapped[UUID] = mapped_column(ForeignKey("ia_conversations.id", ondelete="CASCADE"))
    # Position dans la conversation (1 = première question). Attribuée par le repository.
    numero_ordre: Mapped[int] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(String(16))
    statut: Mapped[str] = mapped_column(String(16))
    # Question de l'analyste, ou texte complet de la réponse (rempli à la fin ; pendant la rédaction, voir les fragments).
    contenu: Mapped[str] = mapped_column(Text, default="", server_default="")
    message_erreur: Mapped[str | None] = mapped_column(Text)
    # Échanges exacts avec l'API Claude pendant cette réponse (blocs de réflexion, appels d'outils et leurs résultats).
    # Rejoués tels quels pour les questions suivantes de la conversation : l'API exige un historique inchangé.
    contenu_api: Mapped[list | None] = mapped_column(JsonDocumentColumnType)
    modele: Mapped[str | None] = mapped_column(String(64))
    jetons_entree: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    jetons_sortie: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Identifiants de logs cités par la réponse ([log:…]) et réellement lus par une recherche de cette réponse.
    references_verifiees: Mapped[list | None] = mapped_column(JsonDocumentColumnType)
    # Identifiants cités mais jamais renvoyés par une recherche : signalés à l'analyste comme non vérifiés.
    references_inconnues: Mapped[list | None] = mapped_column(JsonDocumentColumnType)
    created_at: Mapped[datetime] = mapped_column(TimestampWithTimezoneColumnType, server_default=func.now())
    debut_traitement: Mapped[datetime | None] = mapped_column(TimestampWithTimezoneColumnType)
    fin_traitement: Mapped[datetime | None] = mapped_column(TimestampWithTimezoneColumnType)


class AiMessageFragment(DatabaseModelBase):
    __tablename__ = "ia_fragments_message"
    __table_args__ = (
        CheckConstraint(
            f"type IN ({build_allowed_values_sql_list(AiMessageFragmentType)})", name="type_allowed_values"
        ),
        # Lecture « fragments de ce message après le n° X » à chaque tour de la diffusion en direct.
        Index("ix_ia_fragments_message_message_id_id", "message_id", "id"),
    )

    # Croissant : sert de curseur à l'interface (« donne-moi les fragments après le n° 42 »).
    id: Mapped[int] = mapped_column(AutoIncrementedFragmentIdentifierType, primary_key=True, autoincrement=True)
    message_id: Mapped[UUID] = mapped_column(ForeignKey("ia_messages.id", ondelete="CASCADE"))
    type: Mapped[str] = mapped_column(String(16))
    contenu: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TimestampWithTimezoneColumnType, server_default=func.now())


class AiToolCall(DatabaseModelBase):
    """Une recherche faite par Claude pendant une réponse : trace d'audit affichée sous la réponse."""

    __tablename__ = "ia_appels_outils"
    __table_args__ = (
        CheckConstraint("nom_outil <> ''", name="nom_outil_not_blank"),
        Index("ix_ia_appels_outils_message_id", "message_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    message_id: Mapped[UUID] = mapped_column(ForeignKey("ia_messages.id", ondelete="CASCADE"))
    nom_outil: Mapped[str] = mapped_column(String(64))
    # Libellé lisible affiché à l'analyste (« Comptage des logs (IP 10.0.0.1), par jour »).
    libelle: Mapped[str] = mapped_column(String(255), default="", server_default="")
    arguments: Mapped[dict | None] = mapped_column(JsonDocumentColumnType)
    nombre_resultats: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Identifiants des logs renvoyés à Claude : base de la vérification des références citées.
    identifiants_logs: Mapped[list | None] = mapped_column(JsonDocumentColumnType)
    duree_millisecondes: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    message_erreur: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TimestampWithTimezoneColumnType, server_default=func.now())


class AiConnectionRequest(DatabaseModelBase):
    """Demande d'un administrateur au worker (seul à posséder le jeton Claude Code) : test ou copie du jeton."""

    __tablename__ = "ia_demandes_connexion"
    __table_args__ = (
        CheckConstraint(f"type IN ({build_allowed_values_sql_list(AiConnectionRequestType)})", name="type_allowed_values"),
        CheckConstraint(f"statut IN ({build_allowed_values_sql_list(AiMessageStatus)})", name="statut_allowed_values"),
        CheckConstraint(
            "statut NOT IN ('termine', 'erreur') OR fin_traitement IS NOT NULL", name="fin_traitement_set_when_finished"
        ),
        CheckConstraint("type <> 'test_connexion' OR message IS NOT NULL", name="message_set_for_test"),
        Index("ix_ia_demandes_connexion_statut_created_at", "statut", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    type: Mapped[str] = mapped_column(String(32))
    statut: Mapped[str] = mapped_column(String(16))
    # Test seulement : message envoyé à Claude, puis sa réponse.
    message: Mapped[str | None] = mapped_column(Text)
    reponse: Mapped[str | None] = mapped_column(Text)
    message_erreur: Mapped[str | None] = mapped_column(Text)
    modele: Mapped[str | None] = mapped_column(String(64))
    demande_par: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(TimestampWithTimezoneColumnType, server_default=func.now())
    debut_traitement: Mapped[datetime | None] = mapped_column(TimestampWithTimezoneColumnType)
    fin_traitement: Mapped[datetime | None] = mapped_column(TimestampWithTimezoneColumnType)


class AiAssistantServiceState(DatabaseModelBase):
    """Une seule ligne (id = 1) : signe de vie du worker, lu par l'interface pour dire si l'assistant répond."""

    __tablename__ = "ia_etat_service"
    __table_args__ = (CheckConstraint("id = 1", name="single_row"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    derniere_activite: Mapped[datetime] = mapped_column(TimestampWithTimezoneColumnType)
    # Jeton de l'abonnement Claude présent dans le worker (CLAUDE_CODE_OAUTH_TOKEN).
    claude_code_configure: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    modele: Mapped[str | None] = mapped_column(String(64))
    # Vrai en développement seulement : le jeton est recopié depuis un poste Windows et peut l'être à la demande.
    cle_synchronisable: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # Fin de validité du jeton recopié (jamais le jeton lui-même) ; vide avec un jeton fixe.
    expiration_cle: Mapped[datetime | None] = mapped_column(TimestampWithTimezoneColumnType)
