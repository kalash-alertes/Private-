"""add incidents.conclusion (outcome and recommendations written by the analyst, used in the incident report)

Revision ID: 0010
Revises: 0009

Facultative (NULL = pas encore rédigée), jamais une chaîne vide.
"""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # batch_alter_table : SQLite (tests) ne sait pas ajouter une contrainte CHECK sans recréer la table.
    with op.batch_alter_table("incidents") as batch_operations:
        batch_operations.add_column(sa.Column("conclusion", sa.Text(), nullable=True))
        batch_operations.create_check_constraint(
            op.f("ck_incidents_conclusion_not_blank"), "conclusion IS NULL OR conclusion <> ''"
        )


def downgrade() -> None:
    with op.batch_alter_table("incidents") as batch_operations:
        batch_operations.drop_constraint(op.f("ck_incidents_conclusion_not_blank"), type_="check")
        batch_operations.drop_column("conclusion")
