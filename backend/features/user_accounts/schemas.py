"""Entrées et sorties de la gestion des comptes. Les mots de passe n'apparaissent dans aucune sortie."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.core.utc_datetime_types import StoredUtcDatetime
from backend.features.user_accounts.models import UserRole

# Règle de mot de passe : longueur seulement (recommandation ANSSI / NIST : la longueur compte plus que les classes de
# caractères imposées). 128 au plus : scrypt sur un texte énorme ralentirait le serveur pour rien.
MINIMUM_PASSWORD_LENGTH = 10
MAXIMUM_PASSWORD_LENGTH = 128
USER_NAME_PATTERN = r"^[a-z0-9._-]{3,64}$"


class UserAccountCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    nom_utilisateur: str = Field(pattern=USER_NAME_PATTERN)
    nom_affiche: str = Field(min_length=1, max_length=128)
    role: UserRole
    mot_de_passe: str = Field(min_length=MINIMUM_PASSWORD_LENGTH, max_length=MAXIMUM_PASSWORD_LENGTH)

    @field_validator("nom_utilisateur", mode="before")
    @classmethod
    def normalize_user_name(cls, user_name: str) -> str:
        """Identifiant en minuscules et sans espaces autour : « Alice » et « alice » sont le même compte."""
        return str(user_name).strip().lower()

    @field_validator("nom_affiche", mode="before")
    @classmethod
    def strip_display_name(cls, display_name: str) -> str:
        return str(display_name).strip()


class UserPasswordChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mot_de_passe: str = Field(min_length=MINIMUM_PASSWORD_LENGTH, max_length=MAXIMUM_PASSWORD_LENGTH)


class UserAccountRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    nom_utilisateur: str
    nom_affiche: str
    role: UserRole
    date_creation: StoredUtcDatetime
    date_derniere_connexion: StoredUtcDatetime | None


class SignedInUser(BaseModel):
    """Utilisateur de la requête en cours, après vérification de sa session."""

    model_config = ConfigDict(frozen=True)

    id: UUID
    nom_utilisateur: str
    nom_affiche: str
    role: UserRole

    @property
    def is_administrator(self) -> bool:
        return self.role == UserRole.ADMINISTRATOR


class SignInResult(BaseModel):
    """Connexion réussie : le jeton est à poser dans le cookie de session ; il n'est stocké nulle part en clair."""

    session_token: str
    user: SignedInUser
    expires_at: datetime
