"""Keep active cart constraints and the order-memory cutoff separate from login data."""

import sqlalchemy as sa
from alembic import op

revision = "003_preferences"
down_revision = "002_login"


def upgrade():
    op.create_table(
        "account_preferences",
        sa.Column(
            "user_id", sa.Integer, sa.ForeignKey("eval_accounts.id"), primary_key=True
        ),
        sa.Column("limits", sa.JSON, nullable=False),
        sa.Column("history_after", sa.Integer, nullable=False),
    )
