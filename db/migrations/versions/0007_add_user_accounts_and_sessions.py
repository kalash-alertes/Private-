"""add user accounts (administrateur / analyste) and sign-in sessions

Revision ID: 0007
Revises: 0006

- `utilisateurs` : comptes de l'application ; mot de passe stocké en empreinte scrypt uniquement ; rôle contrôlé en base.
- `sessions_utilisateur` : sessions ouvertes, stockées par l'empreinte SHA-256 de leur jeton ; supprimées avec le compte.
- `journal_audit` : nouveaux types `utilisateur_cree`, `utilisateur_supprime`, `mot_de_passe_modifie`.
Les comptes PostgreSQL de l'assistant IA (soc_ia_lecteur, soc_ia_redacteur) n'ont des droits que sur des objets
listés un par un (migration 0005) : ces nouvelles tables leur restent invisibles.
"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

AUDIT_EVENT_TYPES_BEFORE = (
    "'connexion_reussie', 'connexion_echouee', 'deconnexion', 'incident_cree', 'incident_modifie', "
    "'incident_escalade', 'playbook_cree', 'playbook_modifie', 'playbook_supprime', 'parametres_modifies'"
)
AUDIT_EVENT_TYPES_AFTER = (
    "'connexion_reussie', 'connexion_echouee', 'deconnexion', 'utilisateur_cree', 'utilisateur_supprime', "
    "'mot_de_passe_modifie', 'incident_cree', 'incident_modifie', 'incident_escalade', 'playbook_cree', "
    "'playbook_modifie', 'playbook_supprime', 'parametres_modifies'"
)
AUDIT_EVENT_TYPE_CONSTRAINT_NAME = "ck_journal_audit_type_evenement_allowed_values"


def upgrade() -> None:
    op.create_table(
        "utilisateurs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("nom_utilisateur", sa.String(length=64), nullable=False),
        sa.Column("nom_affiche", sa.String(length=128), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("empreinte_mot_de_passe", sa.String(length=255), nullable=False),
        sa.Column(
            "date_creation", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False
        ),
        sa.Column("date_derniere_connexion", sa.DateTime(timezone=True), nullable=True),
        sa.Column("tentatives_connexion_echouees", sa.Integer(), server_default="0", nullable=False),
        sa.Column("verrouille_jusqu_a", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("role IN ('administrateur', 'analyste')", name=op.f("ck_utilisateurs_role_allowed_values")),
        sa.CheckConstraint("nom_utilisateur <> ''", name=op.f("ck_utilisateurs_nom_utilisateur_not_blank")),
        sa.CheckConstraint("nom_affiche <> ''", name=op.f("ck_utilisateurs_nom_affiche_not_blank")),
        sa.CheckConstraint(
            "tentatives_connexion_echouees >= 0",
            name=op.f("ck_utilisateurs_tentatives_connexion_echouees_not_negative"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_utilisateurs")),
        sa.UniqueConstraint("nom_utilisateur", name=op.f("uq_utilisateurs_nom_utilisateur")),
    )
    op.create_table(
        "sessions_utilisateur",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("utilisateur_id", sa.Uuid(), nullable=False),
        sa.Column("empreinte_jeton", sa.String(length=64), nullable=False),
        sa.Column(
            "date_creation", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False
        ),
        sa.Column("date_expiration", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["utilisateur_id"],
            ["utilisateurs.id"],
            name=op.f("fk_sessions_utilisateur_utilisateur_id_utilisateurs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sessions_utilisateur")),
        sa.UniqueConstraint("empreinte_jeton", name=op.f("uq_sessions_utilisateur_empreinte_jeton")),
    )
    op.create_index("ix_sessions_utilisateur_utilisateur_id", "sessions_utilisateur", ["utilisateur_id"], unique=False)
    _replace_audit_event_type_constraint(AUDIT_EVENT_TYPES_AFTER)


def downgrade() -> None:
    # Les événements des nouveaux types empêcheraient de remettre l'ancienne contrainte : ils sont retirés d'abord.
    op.execute(
        "DELETE FROM journal_audit WHERE type_evenement IN "
        "('utilisateur_cree', 'utilisateur_supprime', 'mot_de_passe_modifie')"
    )
    _replace_audit_event_type_constraint(AUDIT_EVENT_TYPES_BEFORE)
    op.drop_index("ix_sessions_utilisateur_utilisateur_id", table_name="sessions_utilisateur")
    op.drop_table("sessions_utilisateur")
    op.drop_table("utilisateurs")


def _replace_audit_event_type_constraint(allowed_values_sql_list: str) -> None:
    # batch_alter_table : SQLite (tests) ne sait pas modifier une contrainte CHECK sans recréer la table.
    with op.batch_alter_table("journal_audit") as batch_operations:
        batch_operations.drop_constraint(op.f(AUDIT_EVENT_TYPE_CONSTRAINT_NAME), type_="check")
        batch_operations.create_check_constraint(
            op.f(AUDIT_EVENT_TYPE_CONSTRAINT_NAME), f"type_evenement IN ({allowed_values_sql_list})"
        )
