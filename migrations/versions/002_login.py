"""Add a separate password identity for human accounts."""

import sqlalchemy as sa
from alembic import op

revision = "002_login"
down_revision = "001_commerce"


def upgrade():
    op.create_table(
        "logins",
        sa.Column(
            "user_id", sa.Integer, sa.ForeignKey("eval_accounts.id"), primary_key=True
        ),
        sa.Column("email", sa.String, nullable=False, unique=True),
        sa.Column("password_hash", sa.String, nullable=False),
    )
