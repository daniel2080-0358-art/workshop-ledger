import uuid
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from models import (
    Account,
    InvoiceStatus,
    JobStatus,
    JournalEntry,
    LedgerLine,
    Part,
    PaymentStatus,
    PurchaseInvoice,
    PurchaseInvoiceItem,
    ReferenceType,
    Supplier,
    VehicleJob,
)
from services import (
    InsufficientStockError,
    WorkshopRuleError,
    close_vehicle_job,
    consume_part_for_job,
    get_part_stock,
    get_weighted_avg_cost,
    post_purchase_invoice,
)


def _uid() -> str:
    return uuid.uuid4().hex[:8]


def _make_supplier_and_part(db_session):
    tag = _uid()
    supplier = Supplier(name=f"Test Parts Co {tag}", credit_days=15)
    part = Part(
        sku=f"TST-OIL-{tag}",
        canonical_name="Test 5W-30 Synthetic Oil",
        category="Lubricants",
        unit="liter",
        reorder_level=Decimal("5.000"),
    )
    db_session.add_all([supplier, part])
    db_session.commit()
    return supplier, part


def test_unmatched_ocr_invoice_is_blocked(db_session):
    supplier, _ = _make_supplier_and_part(db_session)
    inv = PurchaseInvoice(
        supplier_id=supplier.id,
        invoice_number=f"BILL-{_uid()}",
        invoice_date=date.today(),
        status=InvoiceStatus.DRAFT_OCR,
        subtotal=Decimal("1000.00"),
        tax_amount=Decimal("0.00"),
        total_amount=Decimal("1000.00"),
        items=[
            PurchaseInvoiceItem(
                part_id=None,  # Unmatched OCR line
                raw_description="Mystery Filter",
                quantity=Decimal("2.000"),
                unit_cost=Decimal("500.00"),
                line_total=Decimal("1000.00"),
            )
        ],
    )
    db_session.add(inv)
    db_session.commit()

    with pytest.raises(WorkshopRuleError, match="Unmatched OCR item"):
        post_purchase_invoice(db_session, inv.id)


def test_double_posting_invoice_is_blocked(db_session):
    supplier, part = _make_supplier_and_part(db_session)
    inv = PurchaseInvoice(
        supplier_id=supplier.id,
        invoice_number=f"BILL-{_uid()}",
        invoice_date=date.today(),
        status=InvoiceStatus.VERIFIED,
        subtotal=Decimal("2000.00"),
        tax_amount=Decimal("260.00"),
        total_amount=Decimal("2260.00"),
        items=[
            PurchaseInvoiceItem(
                part_id=part.id,
                raw_description="5W30 Oil",
                quantity=Decimal("2.000"),
                unit_cost=Decimal("1000.00"),
                line_total=Decimal("2000.00"),
            )
        ],
    )
    db_session.add(inv)
    db_session.commit()

    post_purchase_invoice(db_session, inv.id)
    assert inv.status == InvoiceStatus.POSTED

    with pytest.raises(WorkshopRuleError, match="already POSTED"):
        post_purchase_invoice(db_session, inv.id)


def test_negative_stock_guard_blocks_overconsumption(db_session):
    supplier, part = _make_supplier_and_part(db_session)
    inv = PurchaseInvoice(
        supplier_id=supplier.id,
        invoice_number=f"BILL-{_uid()}",
        invoice_date=date.today(),
        status=InvoiceStatus.VERIFIED,
        subtotal=Decimal("2200.00"),
        tax_amount=Decimal("0.00"),
        total_amount=Decimal("2200.00"),
        items=[
            PurchaseInvoiceItem(
                part_id=part.id,
                raw_description="5W30 Oil",
                quantity=Decimal("2.000"),
                unit_cost=Decimal("1100.00"),
                line_total=Decimal("2200.00"),
            )
        ],
    )
    job = VehicleJob(
        job_number=f"JOB-{_uid()}",
        vehicle_plate="BA 12 PA 9999",
        vehicle_model="Hyundai i20",
        customer_name="Sita Gurung",
        status=JobStatus.IN_PROGRESS,
        labor_charge=Decimal("800.00"),
    )
    db_session.add_all([inv, job])
    db_session.commit()

    post_purchase_invoice(db_session, inv.id)

    with pytest.raises(InsufficientStockError, match="Insufficient stock"):
        consume_part_for_job(
            db_session,
            job_id=job.id,
            part_id=part.id,
            quantity=Decimal("5.000"),
            unit_sell_price=Decimal("1450.00"),
        )

    # Stock must remain untouched after rollback
    assert get_part_stock(db_session, part.id) == Decimal("2.000")


def test_full_job_profit_and_weighted_average_cost_lifecycle(db_session):
    supplier, part = _make_supplier_and_part(db_session)

    # Batch 1: 4L @ 1,000 = 4,000
    bill1 = PurchaseInvoice(
        supplier_id=supplier.id,
        invoice_number=f"B1-{_uid()}",
        invoice_date=date.today(),
        status=InvoiceStatus.VERIFIED,
        subtotal=Decimal("4000.00"),
        tax_amount=Decimal("0.00"),
        total_amount=Decimal("4000.00"),
        items=[
            PurchaseInvoiceItem(
                part_id=part.id,
                raw_description="5W30 Batch 1",
                quantity=Decimal("4.000"),
                unit_cost=Decimal("1000.00"),
                line_total=Decimal("4000.00"),
            )
        ],
    )
    # Batch 2: 6L @ 1,200 = 7,200  --> Weighted Avg Cost = 11,200 / 10 = 1,120.00
    bill2 = PurchaseInvoice(
        supplier_id=supplier.id,
        invoice_number=f"B2-{_uid()}",
        invoice_date=date.today(),
        status=InvoiceStatus.VERIFIED,
        subtotal=Decimal("7200.00"),
        tax_amount=Decimal("936.00"),
        total_amount=Decimal("8136.00"),
        items=[
            PurchaseInvoiceItem(
                part_id=part.id,
                raw_description="5W30 Batch 2",
                quantity=Decimal("6.000"),
                unit_cost=Decimal("1200.00"),
                line_total=Decimal("7200.00"),
            )
        ],
    )
    job = VehicleJob(
        job_number=f"JOB-{_uid()}",
        vehicle_plate="BA 14 CHA 3821",
        vehicle_model="Suzuki Swift",
        customer_name="Ramesh Shrestha",
        status=JobStatus.IN_PROGRESS,
        labor_charge=Decimal("1000.00"),
    )
    db_session.add_all([bill1, bill2, job])
    db_session.commit()

    post_purchase_invoice(db_session, bill1.id)
    post_purchase_invoice(db_session, bill2.id)

    assert get_part_stock(db_session, part.id) == Decimal("10.000")
    assert get_weighted_avg_cost(db_session, part.id) == Decimal("1120.00")

    # Install 3.5L on job @ 1,500/L sell price
    # Parts revenue = 3.5 * 1,500 = 5,250.00
    # Parts COGS    = 3.5 * 1,120 = 3,920.00
    consume_part_for_job(
        db_session,
        job_id=job.id,
        part_id=part.id,
        quantity=Decimal("3.500"),
        unit_sell_price=Decimal("1500.00"),
    )
    assert get_part_stock(db_session, part.id) == Decimal("6.500")

    # Close and invoice job in Cash (1000)
    # Total billed = 5,250 + 1,000 = 6,250.00
    # Gross profit = 6,250 - 3,920 = 2,330.00
    # Margin       = 2,330 / 6,250 * 100 = 37.28%
    summary = close_vehicle_job(db_session, job.id, payment_account_code="1000")

    assert summary.parts_revenue == Decimal("5250.00")
    assert summary.labor_revenue == Decimal("1000.00")
    assert summary.total_billed == Decimal("6250.00")
    assert summary.parts_cogs == Decimal("3920.00")
    assert summary.gross_profit == Decimal("2330.00")
    assert summary.profit_margin_pct == Decimal("37.28")
    assert job.status == JobStatus.INVOICED
    assert job.closed_at is not None

    # Double-closing must be blocked
    with pytest.raises(WorkshopRuleError, match="cannot be closed"):
        close_vehicle_job(db_session, job.id)

    # Fire PostgreSQL deferred trigger now to verify all posted entries balance
    db_session.execute(text("SET CONSTRAINTS trg_verify_journal_balanced IMMEDIATE"))

    # Global ledger invariant: total debits MUST equal total credits
    total_debit, total_credit = db_session.execute(
        select(
            func.coalesce(func.sum(LedgerLine.debit), 0),
            func.coalesce(func.sum(LedgerLine.credit), 0),
        )
    ).one()
    assert total_debit == total_credit


def test_trigger_rejects_unbalanced_journal_entry(db_session):
    cash = db_session.scalar(select(Account).where(Account.code == "1000"))
    rev = db_session.scalar(select(Account).where(Account.code == "4000"))

    bad_entry = JournalEntry(
        entry_date=date.today(),
        reference_type=ReferenceType.SHOP_EXPENSE,
        description="Pytest Unbalanced Entry",
        lines=[
            LedgerLine(account_id=cash.id, debit=Decimal("1000.00"), credit=Decimal("0.00")),
            LedgerLine(account_id=rev.id, debit=Decimal("0.00"), credit=Decimal("900.00")),
        ],
    )
    db_session.add(bad_entry)

    with pytest.raises(DBAPIError, match="Unbalanced JournalEntry"):
        db_session.flush()
        db_session.execute(text("SET CONSTRAINTS trg_verify_journal_balanced IMMEDIATE"))
    db_session.rollback()


def test_trigger_rejects_single_line_journal_entry(db_session):
    cash = db_session.scalar(select(Account).where(Account.code == "1000"))

    one_line = JournalEntry(
        entry_date=date.today(),
        reference_type=ReferenceType.SHOP_EXPENSE,
        description="Pytest Single-Line Entry",
        lines=[
            LedgerLine(account_id=cash.id, debit=Decimal("500.00"), credit=Decimal("0.00")),
        ],
    )
    db_session.add(one_line)

    with pytest.raises(DBAPIError, match="must have at least 2 lines"):
        db_session.flush()
        db_session.execute(text("SET CONSTRAINTS trg_verify_journal_balanced IMMEDIATE"))
    db_session.rollback()
