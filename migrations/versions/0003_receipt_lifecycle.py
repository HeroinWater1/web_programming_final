"""Track payment snapshots, trial and source settings, and reversible corrections."""

import sqlalchemy as sa
from alembic import op


revision = "0003_receipt_lifecycle"
down_revision = "0002_balance_features"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("subscriptions", sa.Column("payment_source", sa.String(60)))
    op.add_column("subscriptions", sa.Column("is_trial", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("subscriptions", sa.Column("brand_mode", sa.String(6), nullable=False, server_default="auto"))
    op.add_column("subscriptions", sa.Column("brand_key", sa.String(64)))
    op.add_column("subscriptions", sa.Column("schedule_revision", sa.Integer(), nullable=False, server_default="0"))
    op.create_check_constraint(
        "ck_subscriptions_brand", "subscriptions",
        "(brand_mode = 'manual' AND brand_key IS NOT NULL) OR "
        "(brand_mode IN ('auto', 'none') AND brand_key IS NULL)",
    )
    op.add_column("payments", sa.Column("voided_on", sa.Date()))
    op.add_column("payments", sa.Column("schedule_revision", sa.Integer()))
    op.add_column("payments", sa.Column("billing_day", sa.Integer()))
    op.add_column("payments", sa.Column("next_date_after", sa.Date()))
    op.add_column("payments", sa.Column("was_trial", sa.Boolean()))
    op.add_column("payments", sa.Column("brand_key", sa.String(64)))
    op.drop_constraint("uq_payments_subscription_scheduled_for", "payments", type_="unique")
    op.create_index(
        "uq_payments_active_period", "payments", ["subscription_id", "scheduled_for"],
        unique=True, postgresql_where=sa.text("voided_on IS NULL"),
    )
    # Only a database rolled back from this revision has a per-subscription
    # backup. Restore the new fields without overwriting edits made under 0002.
    op.execute("""
        DO $restore$
        BEGIN
            IF EXISTS (SELECT FROM pg_attribute WHERE attrelid = 'subscriptions'::regclass
                       AND attname = '_balance_0003' AND NOT attisdropped) THEN
                UPDATE subscriptions s SET
                    payment_source = s._balance_0003->>'payment_source',
                    brand_mode = s._balance_0003->>'brand_mode',
                    brand_key = s._balance_0003->>'brand_key',
                    schedule_revision = (s._balance_0003->>'schedule_revision')::integer,
                    is_trial = (s._balance_0003->>'is_trial')::boolean
                        AND NOT EXISTS (SELECT FROM payments WHERE subscription_id = s.id)
                WHERE s._balance_0003 IS NOT NULL;

                UPDATE payments p SET
                    schedule_revision = old.schedule_revision, billing_day = old.billing_day,
                    next_date_after = old.next_date_after, was_trial = old.was_trial,
                    brand_key = old.brand_key
                FROM subscriptions s, jsonb_populate_recordset(
                    NULL::payments, s._balance_0003->'receipts'
                ) old
                WHERE s.id = old.subscription_id AND p.subscription_id = s.id AND p.id = old.id
                    AND p.scheduled_for = old.scheduled_for AND old.voided_on IS NULL;

                INSERT INTO payments
                SELECT old.* FROM subscriptions s, jsonb_populate_recordset(
                    NULL::payments, s._balance_0003->'receipts'
                ) old
                WHERE s.id = old.subscription_id AND old.voided_on IS NOT NULL;
                ALTER TABLE subscriptions DROP COLUMN _balance_0003;
            END IF;
        END $restore$
    """)


def downgrade() -> None:
    # 0002 has no void status and its unique constraint spans *all* payments.
    # Keep snapshots on their owning row so deleting the subscription or
    # downgrading to base also removes the backup. The old app ignores it.
    op.execute("ALTER TABLE subscriptions ADD COLUMN _balance_0003 jsonb")
    op.execute("""
        UPDATE subscriptions s SET _balance_0003 = jsonb_build_object(
            'payment_source', s.payment_source, 'is_trial', s.is_trial,
            'brand_mode', s.brand_mode, 'brand_key', s.brand_key,
            'schedule_revision', s.schedule_revision,
            'receipts', COALESCE((SELECT jsonb_agg(to_jsonb(p)) FROM payments p
                                  WHERE p.subscription_id = s.id), '[]'::jsonb)
        )
    """)
    op.execute("DELETE FROM payments WHERE voided_on IS NOT NULL")
    op.drop_index("uq_payments_active_period", table_name="payments")
    op.create_unique_constraint(
        "uq_payments_subscription_scheduled_for", "payments", ["subscription_id", "scheduled_for"]
    )
    for column in ("voided_on", "schedule_revision", "billing_day", "next_date_after", "was_trial", "brand_key"):
        op.drop_column("payments", column)
    op.drop_constraint("ck_subscriptions_brand", "subscriptions", type_="check")
    for column in ("payment_source", "is_trial", "brand_mode", "brand_key", "schedule_revision"):
        op.drop_column("subscriptions", column)
