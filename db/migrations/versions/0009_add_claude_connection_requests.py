"""add administrator requests to the AI worker: Claude connection test and token synchronization

Revision ID: 0009
Revises: 0008

Seul le conteneur `ia_worker` possède le jeton Claude Code. La page Paramètres > Accès à Claude lui demande donc un test
ou une copie du jeton en déposant une ligne dans `ia_demandes_connexion` ; le signal `ia_demande_connexion` le réveille.
`ia_etat_service` reçoit deux informations écrites par le worker : la copie du jeton est-elle possible, et jusqu'à quand
le jeton est-il valable. Le jeton lui-même n'est JAMAIS écrit en base.
"""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

WRITER_ROLE_NAME = "soc_ia_redacteur"


def upgrade() -> None:
    op.create_table(
        "ia_demandes_connexion",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("type", sa.String(length=32), nullable=False),
        sa.Column("statut", sa.String(length=16), nullable=False),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("reponse", sa.Text(), nullable=True),
        sa.Column("message_erreur", sa.Text(), nullable=True),
        sa.Column("modele", sa.String(length=64), nullable=True),
        sa.Column("demande_par", sa.String(length=128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("debut_traitement", sa.DateTime(timezone=True), nullable=True),
        sa.Column("fin_traitement", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "type IN ('test_connexion', 'synchronisation_cle')", name=op.f("ck_ia_demandes_connexion_type_allowed_values")
        ),
        sa.CheckConstraint(
            "statut IN ('en_attente', 'en_cours', 'termine', 'erreur')",
            name=op.f("ck_ia_demandes_connexion_statut_allowed_values"),
        ),
        sa.CheckConstraint(
            "statut NOT IN ('termine', 'erreur') OR fin_traitement IS NOT NULL",
            name=op.f("ck_ia_demandes_connexion_fin_traitement_set_when_finished"),
        ),
        sa.CheckConstraint(
            "type <> 'test_connexion' OR message IS NOT NULL", name=op.f("ck_ia_demandes_connexion_message_set_for_test")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ia_demandes_connexion")),
    )
    op.create_index("ix_ia_demandes_connexion_statut_created_at", "ia_demandes_connexion", ["statut", "created_at"])
    op.add_column(
        "ia_etat_service", sa.Column("cle_synchronisable", sa.Boolean(), server_default=sa.false(), nullable=False)
    )
    op.add_column("ia_etat_service", sa.Column("expiration_cle", sa.DateTime(timezone=True), nullable=True))
    if op.get_bind().dialect.name != "postgresql":
        return
    # Le worker traite les demandes mais n'en crée pas et n'en supprime pas.
    op.execute(f"GRANT SELECT, UPDATE ON ia_demandes_connexion TO {WRITER_ROLE_NAME}")
    op.execute(
        """
        CREATE OR REPLACE FUNCTION ia_signaler_demande_connexion() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM pg_notify('ia_demande_connexion', NEW.id::text);
            RETURN NEW;
        END
        $$;
        """
    )
    op.execute(
        """
        CREATE TRIGGER ia_demandes_connexion_signaler
        AFTER INSERT ON ia_demandes_connexion
        FOR EACH ROW EXECUTE FUNCTION ia_signaler_demande_connexion();
        """
    )


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS ia_demandes_connexion_signaler ON ia_demandes_connexion")
        op.execute("DROP FUNCTION IF EXISTS ia_signaler_demande_connexion()")
    with op.batch_alter_table("ia_etat_service") as batch_operations:
        batch_operations.drop_column("expiration_cle")
        batch_operations.drop_column("cle_synchronisable")
    op.drop_index("ix_ia_demandes_connexion_statut_created_at", table_name="ia_demandes_connexion")
    op.drop_table("ia_demandes_connexion")
