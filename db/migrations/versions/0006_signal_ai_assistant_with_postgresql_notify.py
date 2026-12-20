"""signal AI assistant events with PostgreSQL NOTIFY; Claude Code subscription instead of an API key

Revision ID: 0006
Revises: 0005

Signaux (PostgreSQL uniquement ; envoyés à la validation de la transaction, donc jamais pour une écriture annulée) :
- `ia_nouvelle_question`  : une réponse « en_attente » est créée  -> le worker lance Claude Code tout de suite ;
- `ia_fragment`           : un morceau de réponse est écrit          -> l'interface le pousse au navigateur ;
- `ia_reponse_terminee`   : la réponse passe « termine » ou « erreur » -> l'interface envoie la réponse complète.
La charge utile est l'identifiant du message de réponse (aucune donnée de log).
Les relectures périodiques restent en secours : un signal perdu (connexion coupée) ne bloque rien.

`ia_etat_service.cle_api_configuree` devient `claude_code_configure` : l'assistant n'utilise plus de clé API mais
le jeton de l'abonnement Claude (CLAUDE_CODE_OAUTH_TOKEN).
"""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # batch_alter_table : SQLite (tests) ne sait pas renommer une colonne avec un ALTER classique via Alembic.
    with op.batch_alter_table("ia_etat_service") as batch_operations:
        batch_operations.alter_column("cle_api_configuree", new_column_name="claude_code_configure")
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute(
        """
        CREATE OR REPLACE FUNCTION ia_signaler_message() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'INSERT' AND NEW.role = 'assistant' AND NEW.statut = 'en_attente' THEN
                PERFORM pg_notify('ia_nouvelle_question', NEW.id::text);
            ELSIF TG_OP = 'UPDATE' AND NEW.statut IN ('termine', 'erreur') AND OLD.statut IS DISTINCT FROM NEW.statut THEN
                PERFORM pg_notify('ia_reponse_terminee', NEW.id::text);
            END IF;
            RETURN NEW;
        END
        $$;
        """
    )
    op.execute(
        """
        CREATE TRIGGER ia_messages_signaler
        AFTER INSERT OR UPDATE OF statut ON ia_messages
        FOR EACH ROW EXECUTE FUNCTION ia_signaler_message();
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION ia_signaler_fragment() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM pg_notify('ia_fragment', NEW.message_id::text);
            RETURN NEW;
        END
        $$;
        """
    )
    op.execute(
        """
        CREATE TRIGGER ia_fragments_message_signaler
        AFTER INSERT ON ia_fragments_message
        FOR EACH ROW EXECUTE FUNCTION ia_signaler_fragment();
        """
    )


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS ia_fragments_message_signaler ON ia_fragments_message")
        op.execute("DROP FUNCTION IF EXISTS ia_signaler_fragment()")
        op.execute("DROP TRIGGER IF EXISTS ia_messages_signaler ON ia_messages")
        op.execute("DROP FUNCTION IF EXISTS ia_signaler_message()")
    with op.batch_alter_table("ia_etat_service") as batch_operations:
        batch_operations.alter_column("claude_code_configure", new_column_name="cle_api_configuree")
