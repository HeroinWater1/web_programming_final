"""Create the users, subscriptions, and payments tables."""

import sqlalchemy as sa
from alembic import op


revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("email", sa.String(254), nullable=False),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.UniqueConstraint("email", name="uq_users_email"),
    )
    op.create_table(
        "subscriptions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("category", sa.String(60), nullable=False),
        sa.Column("monthly_cost", sa.Numeric(12, 2), nullable=False),
        sa.Column("next_payment_date", sa.Date(), nullable=False),
        sa.Column("billing_day", sa.Integer(), nullable=False),
        sa.Column("archived", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.CheckConstraint("monthly_cost > 0", name="ck_subscriptions_positive_cost"),
        sa.CheckConstraint("billing_day BETWEEN 1 AND 31", name="ck_subscriptions_billing_day"),
    )
    op.create_index(
        "ix_subscriptions_owner_date", "subscriptions", ["user_id", "archived", "next_payment_date"]
    )
    op.create_table(
        "payments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "subscription_id", sa.Integer(), sa.ForeignKey("subscriptions.id"), nullable=False
        ),
        sa.Column("subscription_name", sa.String(100), nullable=False),
        sa.Column("category", sa.String(60), nullable=False),
        sa.Column("scheduled_for", sa.Date(), nullable=False),
        sa.Column("paid_on", sa.Date(), nullable=False),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.CheckConstraint("amount > 0", name="ck_payments_positive_amount"),
        sa.UniqueConstraint(
            "subscription_id", "scheduled_for", name="uq_payments_subscription_scheduled_for"
        ),
    )
    op.create_index("ix_payments_subscription_paid_on", "payments", ["subscription_id", "paid_on"])


def downgrade() -> None:
    op.drop_table("payments")
    op.drop_table("subscriptions")
    op.drop_table("users")
