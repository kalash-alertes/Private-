"""add AI assistant: conversations queue, streamed fragments, tool call audit, restricted database roles

Revision ID: 0005
Revises: 0004

Sur PostgreSQL uniquement (les tests SQLite n'ont ni schéma ni rôles) :
- schéma `ia_lecture` : vues des seules colonnes utiles à Claude (logs, incidents, playbooks, étapes) ;
- rôle `soc_ia_lecteur` : CONNECT + lecture de ces vues, rien d'autre (aucune table de base, aucune écriture,
  transactions en lecture seule par défaut, requêtes limitées à 5 s) ;
- rôle `soc_ia_redacteur` (compte du worker) : lecture/écriture limitée aux tables ia_* ;
- CONNECT et TEMPORARY retirés à PUBLIC sur la base : un rôle créé plus tard n'y entre pas par défaut.
Les deux rôles sont créés SANS droit de connexion (NOLOGIN) : `scripts/configure_ai_database_roles.py`, lancé au
démarrage du backend, leur donne un mot de passe venu du .env (jamais écrit dans le code ni dans une migration).
"""

from alembic import op
import sqlalchemy as sa

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

READER_ROLE_NAME = "soc_ia_lecteur"
WRITER_ROLE_NAME = "soc_ia_redacteur"
READONLY_VIEWS_SCHEMA = "ia_lecture"

READONLY_VIEW_DEFINITIONS = {
    "logs": "SELECT id, identifiant_source, date_evenement, type, criticite_source, donnees_brutes FROM public.logs",
    "incidents": (
        "SELECT id, numero_reference, log_id, titre, categorie, statut, criticite_actuelle, faux_positif, "
        "justification, assigne_a, playbook_id, created_at, closed_at, traite_le, escalade_le FROM public.incidents"
    ),
    "playbooks": "SELECT id, nom, description, categorie, source FROM public.playbooks",
    "etapes_playbook": "SELECT id, playbook_id, ordre, titre, description FROM public.etapes_playbook",
}


def upgrade() -> None:
    op.create_table(
        "ia_conversations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("identifiant_utilisateur", sa.String(length=64), nullable=False),
        sa.Column("nom_affiche", sa.String(length=120), nullable=True),
        sa.Column("titre", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.CheckConstraint(
            "identifiant_utilisateur <> ''", name=op.f("ck_ia_conversations_identifiant_utilisateur_not_blank")
        ),
        sa.CheckConstraint("titre <> ''", name=op.f("ck_ia_conversations_titre_not_blank")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ia_conversations")),
    )
    op.create_index(
        "ix_ia_conversations_identifiant_utilisateur_updated_at",
        "ia_conversations",
        ["identifiant_utilisateur", "updated_at"],
    )

    op.create_table(
        "ia_messages",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("numero_ordre", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("statut", sa.String(length=16), nullable=False),
        sa.Column("contenu", sa.Text(), server_default="", nullable=False),
        sa.Column("message_erreur", sa.Text(), nullable=True),
        sa.Column("contenu_api", sa.JSON().with_variant(sa.dialects.postgresql.JSONB(), "postgresql"), nullable=True),
        sa.Column("modele", sa.String(length=64), nullable=True),
        sa.Column("jetons_entree", sa.Integer(), server_default="0", nullable=False),
        sa.Column("jetons_sortie", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "references_verifiees", sa.JSON().with_variant(sa.dialects.postgresql.JSONB(), "postgresql"), nullable=True
        ),
        sa.Column(
            "references_inconnues", sa.JSON().with_variant(sa.dialects.postgresql.JSONB(), "postgresql"), nullable=True
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("debut_traitement", sa.DateTime(timezone=True), nullable=True),
        sa.Column("fin_traitement", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("role IN ('analyste', 'assistant')", name=op.f("ck_ia_messages_role_allowed_values")),
        sa.CheckConstraint(
            "statut IN ('en_attente', 'en_cours', 'termine', 'erreur')", name=op.f("ck_ia_messages_statut_allowed_values")
        ),
        sa.CheckConstraint(
            "statut NOT IN ('termine', 'erreur') OR fin_traitement IS NOT NULL",
            name=op.f("ck_ia_messages_fin_traitement_set_when_finished"),
        ),
        sa.CheckConstraint("numero_ordre >= 1", name=op.f("ck_ia_messages_numero_ordre_positive")),
        sa.CheckConstraint(
            "jetons_entree >= 0 AND jetons_sortie >= 0", name=op.f("ck_ia_messages_jetons_not_negative")
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["ia_conversations.id"],
            name=op.f("fk_ia_messages_conversation_id_ia_conversations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ia_messages")),
        sa.UniqueConstraint("conversation_id", "numero_ordre", name="uq_ia_messages_conversation_id_numero_ordre"),
    )
    op.create_index("ix_ia_messages_statut_created_at", "ia_messages", ["statut", "created_at"])

    op.create_table(
        "ia_fragments_message",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), autoincrement=True, nullable=False),
        sa.Column("message_id", sa.Uuid(), nullable=False),
        sa.Column("type", sa.String(length=16), nullable=False),
        sa.Column("contenu", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.CheckConstraint(
            "type IN ('texte', 'recherche', 'etat')", name=op.f("ck_ia_fragments_message_type_allowed_values")
        ),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["ia_messages.id"],
            name=op.f("fk_ia_fragments_message_message_id_ia_messages"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ia_fragments_message")),
    )
    op.create_index("ix_ia_fragments_message_message_id_id", "ia_fragments_message", ["message_id", "id"])

    op.create_table(
        "ia_appels_outils",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("message_id", sa.Uuid(), nullable=False),
        sa.Column("nom_outil", sa.String(length=64), nullable=False),
        sa.Column("libelle", sa.String(length=255), server_default="", nullable=False),
        sa.Column("arguments", sa.JSON().with_variant(sa.dialects.postgresql.JSONB(), "postgresql"), nullable=True),
        sa.Column("nombre_resultats", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "identifiants_logs", sa.JSON().with_variant(sa.dialects.postgresql.JSONB(), "postgresql"), nullable=True
        ),
        sa.Column("duree_millisecondes", sa.Integer(), server_default="0", nullable=False),
        sa.Column("message_erreur", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.CheckConstraint("nom_outil <> ''", name=op.f("ck_ia_appels_outils_nom_outil_not_blank")),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["ia_messages.id"],
            name=op.f("fk_ia_appels_outils_message_id_ia_messages"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ia_appels_outils")),
    )
    op.create_index("ix_ia_appels_outils_message_id", "ia_appels_outils", ["message_id"])

    op.create_table(
        "ia_etat_service",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("derniere_activite", sa.DateTime(timezone=True), nullable=False),
        sa.Column("cle_api_configuree", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("modele", sa.String(length=64), nullable=True),
        sa.CheckConstraint("id = 1", name=op.f("ck_ia_etat_service_single_row")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ia_etat_service")),
    )

    if op.get_bind().dialect.name == "postgresql":
        _create_restricted_roles_and_views()


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        _drop_restricted_roles_and_views()
    op.drop_table("ia_etat_service")
    op.drop_index("ix_ia_appels_outils_message_id", table_name="ia_appels_outils")
    op.drop_table("ia_appels_outils")
    op.drop_index("ix_ia_fragments_message_message_id_id", table_name="ia_fragments_message")
    op.drop_table("ia_fragments_message")
    op.drop_index("ix_ia_messages_statut_created_at", table_name="ia_messages")
    op.drop_table("ia_messages")
    op.drop_index("ix_ia_conversations_identifiant_utilisateur_updated_at", table_name="ia_conversations")
    op.drop_table("ia_conversations")


def _create_restricted_roles_and_views() -> None:
    # Les rôles sont communs à tout le serveur PostgreSQL : ils peuvent déjà exister (autre base, migration rejouée).
    for role_name in (READER_ROLE_NAME, WRITER_ROLE_NAME):
        op.execute(
            f"""
            DO $$
            BEGIN
                IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{role_name}') THEN
                    CREATE ROLE {role_name} NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION
                        NOBYPASSRLS CONNECTION LIMIT 20;
                END IF;
            END
            $$;
            """
        )
    # Garde-fous appliqués à chaque connexion de ces rôles. Un rôle peut les changer lui-même avec SET (vérifié par
    # des tests publiés en 2026) : ils complètent les droits, la vraie barrière reste l'absence de droit d'écriture.
    op.execute(f"ALTER ROLE {READER_ROLE_NAME} SET default_transaction_read_only = on")
    op.execute(f"ALTER ROLE {READER_ROLE_NAME} SET statement_timeout = '5s'")
    op.execute(f"ALTER ROLE {READER_ROLE_NAME} SET idle_in_transaction_session_timeout = '30s'")
    op.execute(f"ALTER ROLE {WRITER_ROLE_NAME} SET statement_timeout = '10s'")
    op.execute(f"ALTER ROLE {WRITER_ROLE_NAME} SET idle_in_transaction_session_timeout = '60s'")

    # Personne n'entre dans la base par défaut ; seuls les rôles nommés y ont accès (le propriétaire garde ses droits).
    op.execute(
        f"""
        DO $$
        BEGIN
            EXECUTE format('REVOKE CONNECT, TEMPORARY ON DATABASE %I FROM PUBLIC', current_database());
            EXECUTE format('GRANT CONNECT ON DATABASE %I TO {READER_ROLE_NAME}, {WRITER_ROLE_NAME}', current_database());
        END
        $$;
        """
    )
    # Aucun droit sur le schéma public pour le lecteur : il ne voit que ia_lecture.
    op.execute(f"REVOKE ALL ON SCHEMA public FROM {READER_ROLE_NAME}")

    op.execute(f"CREATE SCHEMA IF NOT EXISTS {READONLY_VIEWS_SCHEMA}")
    op.execute(f"REVOKE ALL ON SCHEMA {READONLY_VIEWS_SCHEMA} FROM PUBLIC")
    for view_name, view_query in READONLY_VIEW_DEFINITIONS.items():
        # Vue exécutée avec les droits de son propriétaire : le lecteur n'a besoin d'aucun droit sur les tables.
        op.execute(f"CREATE OR REPLACE VIEW {READONLY_VIEWS_SCHEMA}.{view_name} AS {view_query}")
        op.execute(f"REVOKE ALL ON {READONLY_VIEWS_SCHEMA}.{view_name} FROM PUBLIC")
        op.execute(f"GRANT SELECT ON {READONLY_VIEWS_SCHEMA}.{view_name} TO {READER_ROLE_NAME}")
    op.execute(f"GRANT USAGE ON SCHEMA {READONLY_VIEWS_SCHEMA} TO {READER_ROLE_NAME}")

    # Rédacteur (worker) : uniquement les tables de l'assistant, et seulement les opérations nécessaires.
    op.execute(f"GRANT USAGE ON SCHEMA public TO {WRITER_ROLE_NAME}")
    op.execute(f"GRANT SELECT, UPDATE ON ia_messages TO {WRITER_ROLE_NAME}")
    op.execute(f"GRANT SELECT, INSERT ON ia_fragments_message, ia_appels_outils TO {WRITER_ROLE_NAME}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON ia_etat_service TO {WRITER_ROLE_NAME}")
    op.execute(f"GRANT USAGE ON SEQUENCE ia_fragments_message_id_seq TO {WRITER_ROLE_NAME}")


def _drop_restricted_roles_and_views() -> None:
    op.execute(f"DROP SCHEMA IF EXISTS {READONLY_VIEWS_SCHEMA} CASCADE")
    for role_name in (READER_ROLE_NAME, WRITER_ROLE_NAME):
        op.execute(
            f"""
            DO $$
            BEGIN
                IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{role_name}') THEN
                    EXECUTE format('REVOKE ALL ON DATABASE %I FROM {role_name}', current_database());
                    REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {role_name};
                    REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {role_name};
                    REVOKE ALL ON SCHEMA public FROM {role_name};
                END IF;
            END
            $$;
            """
        )
    # Les rôles ne sont pas supprimés : ils peuvent servir à une autre base du même serveur (ex. base de test).
    op.execute(
        """
        DO $$
        BEGIN
            EXECUTE format('GRANT CONNECT, TEMPORARY ON DATABASE %I TO PUBLIC', current_database());
        END
        $$;
        """
    )
