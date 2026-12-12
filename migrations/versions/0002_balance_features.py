"""Store monthly limits, usage and renewal decisions."""

import sqlalchemy as sa
from alembic import op


revision = "0002_balance_features"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("subscriptions", sa.Column("personal_share", sa.Numeric(12, 2)))
    op.add_column("subscriptions", sa.Column("review_days", sa.Integer()))
    op.create_check_constraint(
        "ck_subscriptions_personal_share", "subscriptions", "personal_share BETWEEN 0 AND monthly_cost"
    )
    op.create_check_constraint(
        "ck_subscriptions_review_days", "subscriptions", "review_days BETWEEN 1 AND 365"
    )

    op.create_table(
        "subscription_periods",
        sa.Column(
            "subscription_id", sa.Integer(), sa.ForeignKey("subscriptions.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("period_date", sa.Date(), primary_key=True),
        sa.Column("usage_count", sa.Integer()),
        sa.Column("decision", sa.String(5)),
        sa.Column("decided_on", sa.Date()),
        sa.Column("review_on", sa.Date()),
        sa.Column("note", sa.String(500)),
        sa.CheckConstraint(
            "usage_count IS NULL OR (usage_count >= 0 AND EXTRACT(DAY FROM period_date) = 1)",
            name="ck_subscription_periods_usage",
        ),
        sa.CheckConstraint(
            "(decision IS NULL AND decided_on IS NULL AND review_on IS NULL AND note IS NULL)"
            " OR (decision IS NOT NULL AND decided_on IS NOT NULL AND note IS NOT NULL AND"
            " ((decision = 'keep' AND review_on IS NULL) OR"
            " (decision = 'later' AND review_on IS NOT NULL AND review_on > decided_on)))",
            name="ck_subscription_periods_renewal",
        ),
    )
    op.create_table(
        "monthly_limits",
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("month", sa.Date(), primary_key=True),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.CheckConstraint("EXTRACT(DAY FROM month) = 1", name="ck_monthly_limits_month_start"),
        sa.CheckConstraint("amount >= 0", name="ck_monthly_limits_amount"),
    )


def downgrade() -> None:
    op.drop_table("monthly_limits")
    op.drop_table("subscription_periods")
    op.drop_constraint("ck_subscriptions_review_days", "subscriptions", type_="check")
    op.drop_constraint("ck_subscriptions_personal_share", "subscriptions", type_="check")
    op.drop_column("subscriptions", "review_days")
    op.drop_column("subscriptions", "personal_share")
