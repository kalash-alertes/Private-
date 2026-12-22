"""add the « incident_supprime » audit event type (incident deletion)

Revision ID: 0008
Revises: 0007

Un incident peut maintenant être supprimé depuis sa fiche. Ses étapes de playbook cochées et son aide-mémoire partent avec
lui (ON DELETE CASCADE, déjà en place) ; le log d'origine reste. La suppression est tracée dans `journal_audit` avec un
nouveau type d'événement, autorisé ici par la contrainte CHECK.
"""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

AUDIT_EVENT_TYPES_BEFORE = (
    "'connexion_reussie', 'connexion_echouee', 'deconnexion', 'utilisateur_cree', 'utilisateur_supprime', "
    "'mot_de_passe_modifie', 'incident_cree', 'incident_modifie', 'incident_escalade', 'playbook_cree', "
    "'playbook_modifie', 'playbook_supprime', 'parametres_modifies'"
)
AUDIT_EVENT_TYPES_AFTER = (
    "'connexion_reussie', 'connexion_echouee', 'deconnexion', 'utilisateur_cree', 'utilisateur_supprime', "
    "'mot_de_passe_modifie', 'incident_cree', 'incident_modifie', 'incident_escalade', 'incident_supprime', "
    "'playbook_cree', 'playbook_modifie', 'playbook_supprime', 'parametres_modifies'"
)
AUDIT_EVENT_TYPE_CONSTRAINT_NAME = "ck_journal_audit_type_evenement_allowed_values"


def upgrade() -> None:
    _replace_audit_event_type_constraint(AUDIT_EVENT_TYPES_AFTER)


def downgrade() -> None:
    # Les événements du nouveau type empêcheraient de remettre l'ancienne contrainte : ils sont retirés d'abord.
    op.execute("DELETE FROM journal_audit WHERE type_evenement = 'incident_supprime'")
    _replace_audit_event_type_constraint(AUDIT_EVENT_TYPES_BEFORE)


def _replace_audit_event_type_constraint(allowed_values_sql_list: str) -> None:
    # batch_alter_table : SQLite (tests) ne sait pas modifier une contrainte CHECK sans recréer la table.
    with op.batch_alter_table("journal_audit") as batch_operations:
        batch_operations.drop_constraint(op.f(AUDIT_EVENT_TYPE_CONSTRAINT_NAME), type_="check")
        batch_operations.create_check_constraint(
            op.f(AUDIT_EVENT_TYPE_CONSTRAINT_NAME), f"type_evenement IN ({allowed_values_sql_list})"
        )
