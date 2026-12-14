import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from db import engine
from init_db import init_db
from models import Account, AccountType, NormalBalance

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


@pytest.fixture(scope="session", autouse=True)
def ensure_schema():
    """Runs once per pytest session before any test starts."""
    init_db()


@pytest.fixture()
def db_session():
    """
    Provides a real PostgreSQL session wrapped in an outer rollback transaction.
    Every test runs against real constraints and triggers, then rolls back cleanly.
    """
    connection = engine.connect()
    outer_tx = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")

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

    try:
        yield session
    finally:
        session.close()
        outer_tx.rollback()
        connection.close()
