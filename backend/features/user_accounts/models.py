"""Tables `utilisateurs` (comptes de l'application) et `sessions_utilisateur` (connexions ouvertes).

Deux rôles seulement, contrôlés en base : `administrateur` (tout, y compris la gestion des comptes) et `analyste`
(tout sauf la gestion des comptes). Le mot de passe n'est jamais stocké : seulement son empreinte scrypt
(voir password_hashing.py). Une session n'est stockée que par l'empreinte SHA-256 de son jeton : une fuite de la
table ne permet pas de reprendre une session ouverte.
"""

from datetime import datetime
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.criticality import build_allowed_values_sql_list
from backend.core.database import DatabaseModelBase, TimestampWithTimezoneColumnType


class UserRole(StrEnum):
    ADMINISTRATOR = "administrateur"
    ANALYST = "analyste"


class UserAccount(DatabaseModelBase):
    __tablename__ = "utilisateurs"
    __table_args__ = (
        CheckConstraint(f"role IN ({build_allowed_values_sql_list(UserRole)})", name="role_allowed_values"),
        CheckConstraint("nom_utilisateur <> ''", name="nom_utilisateur_not_blank"),
        CheckConstraint("nom_affiche <> ''", name="nom_affiche_not_blank"),
        CheckConstraint("tentatives_connexion_echouees >= 0", name="tentatives_connexion_echouees_not_negative"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    # Identifiant de connexion, toujours en minuscules (le service le normalise) : unicité insensible à la casse.
    nom_utilisateur: Mapped[str] = mapped_column(String(64), unique=True)
    nom_affiche: Mapped[str] = mapped_column(String(128))
    role: Mapped[str] = mapped_column(String(32))
    empreinte_mot_de_passe: Mapped[str] = mapped_column(String(255))
    date_creation: Mapped[datetime] = mapped_column(TimestampWithTimezoneColumnType, server_default=func.now())
    date_derniere_connexion: Mapped[datetime | None] = mapped_column(TimestampWithTimezoneColumnType)
    # Protection contre les essais de mots de passe : compteur remis à zéro à chaque connexion réussie.
    tentatives_connexion_echouees: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    verrouille_jusqu_a: Mapped[datetime | None] = mapped_column(TimestampWithTimezoneColumnType)


class UserSession(DatabaseModelBase):
    __tablename__ = "sessions_utilisateur"
    __table_args__ = (Index("ix_sessions_utilisateur_utilisateur_id", "utilisateur_id"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    # Supprimer un compte ferme toutes ses sessions (ON DELETE CASCADE).
    utilisateur_id: Mapped[UUID] = mapped_column(ForeignKey("utilisateurs.id", ondelete="CASCADE"))
    empreinte_jeton: Mapped[str] = mapped_column(String(64), unique=True)
    date_creation: Mapped[datetime] = mapped_column(TimestampWithTimezoneColumnType, server_default=func.now())
    date_expiration: Mapped[datetime] = mapped_column(TimestampWithTimezoneColumnType)
