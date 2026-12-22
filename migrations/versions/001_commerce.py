"""Bootstrap new installs or adopt matching Day 2 tables without changing data."""

import sqlalchemy as sa
from alembic import op

revision = "001_commerce"
down_revision = None


def upgrade():
    existing = sa.inspect(op.get_bind())

    def present(table, required):
        if not existing.has_table(table):
            return False
        columns = {c["name"] for c in existing.get_columns(table)}
        if columns != set(required.split()):
            raise RuntimeError(
                f"Unexpected columns in {table}. Review before migrating."
            )
        return True

    if not present("eval_accounts", "id token_digest expires_at profile cart version"):
        op.create_table(
            "eval_accounts",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("token_digest", sa.String, nullable=False, unique=True),
            sa.Column("expires_at", sa.Integer, nullable=False),
            sa.Column("profile", sa.JSON, nullable=False),
            sa.Column("cart", sa.JSON, nullable=False),
            sa.Column("version", sa.Integer, nullable=False),
        )
    if not present(
        "order_previews", "user_id confirmation_digest summary expires_at second_digest"
    ):
        op.create_table(
            "order_previews",
            sa.Column(
                "user_id",
                sa.Integer,
                sa.ForeignKey("eval_accounts.id"),
                primary_key=True,
            ),
            sa.Column("confirmation_digest", sa.String, nullable=False, unique=True),
            sa.Column("summary", sa.JSON, nullable=False),
            sa.Column("expires_at", sa.Integer, nullable=False),
            sa.Column("second_digest", sa.String),
        )
    if not present("orders", "id user_id cart_version summary placed_at cancelled_at"):
        op.create_table(
            "orders",
            sa.Column("id", sa.String, primary_key=True),
            sa.Column(
                "user_id", sa.Integer, sa.ForeignKey("eval_accounts.id"), nullable=False
            ),
            sa.Column("cart_version", sa.Integer, nullable=False),
            sa.Column("summary", sa.JSON, nullable=False),
            sa.Column("placed_at", sa.Integer, nullable=False),
            sa.Column("cancelled_at", sa.Integer),
            sa.UniqueConstraint("user_id", "cart_version"),
        )
        op.create_index("ix_orders_user_id", "orders", ["user_id"])
