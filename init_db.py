from sqlalchemy import select

from db import SessionLocal, engine
from models import Account, AccountType, Base, NormalBalance

REQUIRED_ACCOUNTS = [
    ("1000", "Cash in Hand", AccountType.ASSET, NormalBalance.DEBIT),
    ("1100", "Bank / Digital Wallet", AccountType.ASSET, NormalBalance.DEBIT),
    ("1200", "Parts Inventory", AccountType.ASSET, NormalBalance.DEBIT),
    ("1300", "Accounts Receivable", AccountType.ASSET, NormalBalance.DEBIT),
    ("1400", "Input VAT / Purchase Tax", AccountType.ASSET, NormalBalance.DEBIT),
    ("2000", "Accounts Payable", AccountType.LIABILITY, NormalBalance.CREDIT),
    ("4000", "Parts Sales Revenue", AccountType.REVENUE, NormalBalance.CREDIT),
    ("4100", "Labor & Service Revenue", AccountType.REVENUE, NormalBalance.CREDIT),
    ("5000", "Cost of Goods Sold (COGS)", AccountType.EXPENSE, NormalBalance.DEBIT),
]

CREATE_TRIGGER_FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION verify_journal_entry_balanced()
RETURNS TRIGGER AS $$
DECLARE
    target_entry_id UUID;
    total_debit     NUMERIC(14, 2);
    total_credit    NUMERIC(14, 2);
    line_count      INTEGER;
BEGIN
    target_entry_id := COALESCE(NEW.journal_entry_id, OLD.journal_entry_id);

    SELECT
        COALESCE(SUM(debit), 0),
        COALESCE(SUM(credit), 0),
        COUNT(*)
    INTO total_debit, total_credit, line_count
    FROM ledger_lines
    WHERE journal_entry_id = target_entry_id;

    IF line_count < 2 THEN
        RAISE EXCEPTION 'JournalEntry %% must have at least 2 lines (found %%)',
            target_entry_id, line_count;
    END IF;

    IF total_debit <> total_credit THEN
        RAISE EXCEPTION 'Unbalanced JournalEntry %%: debit (%%) != credit (%%)',
            target_entry_id, total_debit, total_credit;
    END IF;

    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
"""


def seed_required_accounts() -> None:
    """Idempotently inserts starter Chart of Accounts if missing."""
    with SessionLocal() as session:
        for code, name, acc_type, norm_bal in REQUIRED_ACCOUNTS:
            if not session.scalar(select(Account).where(Account.code == code)):
                session.add(
                    Account(
                        code=code,
                        name=name,
                        account_type=acc_type,
                        normal_balance=norm_bal,
                    )
                )
        session.commit()


def init_db() -> None:
    """Creates all missing tables, columns, deferred trigger, and starter accounts."""
    Base.metadata.create_all(bind=engine)

    with engine.begin() as conn:
        conn.exec_driver_sql("""
            ALTER TABLE inventory_movements
            ADD COLUMN IF NOT EXISTS purchase_item_id UUID
                REFERENCES purchase_invoice_items(id) ON DELETE RESTRICT,
            ADD COLUMN IF NOT EXISTS vehicle_job_id UUID
                REFERENCES vehicle_jobs(id) ON DELETE RESTRICT;
        """)
        conn.exec_driver_sql("""
            CREATE INDEX IF NOT EXISTS ix_inventory_movements_vehicle_job_id
            ON inventory_movements (vehicle_job_id);
        """)
        conn.exec_driver_sql(CREATE_TRIGGER_FUNCTION_SQL)
        conn.exec_driver_sql(
            "DROP TRIGGER IF EXISTS trg_verify_journal_balanced ON ledger_lines;"
        )
        conn.exec_driver_sql("""
            CREATE CONSTRAINT TRIGGER trg_verify_journal_balanced
            AFTER INSERT OR UPDATE OR DELETE ON ledger_lines
            DEFERRABLE INITIALLY DEFERRED
            FOR EACH ROW
            EXECUTE FUNCTION verify_journal_entry_balanced();
        """)

    seed_required_accounts()


if __name__ == "__main__":
    init_db()
    print("Database schema, balance trigger, and starter accounts are fully synced!")
