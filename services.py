import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from models import (
    Account,
    InventoryMovement,
    InvoiceStatus,
    JobStatus,
    JournalEntry,
    LedgerLine,
    MovementType,
    Part,
    PaymentStatus,
    PurchaseInvoice,
    ReferenceType,
    VehicleJob,
)

TWO_PLACES = Decimal("0.01")
ALLOWED_SETTLEMENT_ACCOUNTS = ("1000", "1100", "1300")


class WorkshopRuleError(ValueError):
    """Raised when a business rule (unmatched OCR, negative stock, etc.) fails."""


class InsufficientStockError(WorkshopRuleError):
    """Raised when trying to use more parts than currently exist on the shelf."""


@dataclass(frozen=True)
class JobInvoiceSummary:
    job_number: str
    parts_revenue: Decimal
    labor_revenue: Decimal
    total_billed: Decimal
    parts_cogs: Decimal
    gross_profit: Decimal
    profit_margin_pct: Decimal
    journal_entry_id: uuid.UUID


def _get_account(session: Session, code: str) -> Account:
    account = session.scalar(select(Account).where(Account.code == code))
    if not account:
        raise WorkshopRuleError(f"Required account code '{code}' is missing from accounts.")
    return account


def get_part_stock(session: Session, part_id: uuid.UUID) -> Decimal:
    """Returns live on-hand stock for a part by summing all append-only movements."""
    total = session.scalar(
        select(func.coalesce(func.sum(InventoryMovement.quantity_delta), 0)).where(
            InventoryMovement.part_id == part_id
        )
    )
    return Decimal(total)


def get_weighted_avg_cost(session: Session, part_id: uuid.UUID) -> Decimal:
    """Computes weighted average unit cost from historical PURCHASE_IN rows."""
    total_cost, total_qty = session.execute(
        select(
            func.coalesce(
                func.sum(InventoryMovement.quantity_delta * InventoryMovement.unit_cost), 0
            ),
            func.coalesce(func.sum(InventoryMovement.quantity_delta), 0),
        ).where(
            InventoryMovement.part_id == part_id,
            InventoryMovement.movement_type == MovementType.PURCHASE_IN,
        )
    ).one()

    total_qty = Decimal(total_qty)
    if total_qty <= Decimal("0"):
        return Decimal("0.00")

    return (Decimal(total_cost) / total_qty).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def post_purchase_invoice(
    session: Session,
    invoice_id: uuid.UUID,
    paid_from_account_code: Optional[str] = None,
) -> JournalEntry:
    """Atomically posts a verified supplier bill to inventory and double-entry ledger."""
    try:
        invoice = session.scalar(
            select(PurchaseInvoice)
            .where(PurchaseInvoice.id == invoice_id)
            .with_for_update()
        )
        if not invoice:
            raise WorkshopRuleError("Purchase invoice not found.")

        if invoice.status == InvoiceStatus.POSTED:
            raise WorkshopRuleError(f"Invoice #{invoice.invoice_number} is already POSTED.")
        if invoice.status == InvoiceStatus.VOID:
            raise WorkshopRuleError(f"Invoice #{invoice.invoice_number} is VOID.")
        if not invoice.items:
            raise WorkshopRuleError("Cannot post an invoice with zero line items.")

        items_sum = Decimal("0.00")
        for item in invoice.items:
            if item.part_id is None:
                raise WorkshopRuleError(
                    f"Unmatched OCR item '{item.raw_description}'. "
                    "Map every line to a Part SKU before posting."
                )
            items_sum += item.line_total

        if items_sum != invoice.subtotal:
            raise WorkshopRuleError(
                f"Line items sum ({items_sum}) does not match subtotal ({invoice.subtotal})."
            )
        if invoice.subtotal + invoice.tax_amount != invoice.total_amount:
            raise WorkshopRuleError(
                f"Subtotal ({invoice.subtotal}) + Tax ({invoice.tax_amount}) "
                f"does not match Total ({invoice.total_amount})."
            )

        for item in invoice.items:
            session.add(
                InventoryMovement(
                    part_id=item.part_id,
                    movement_type=MovementType.PURCHASE_IN,
                    quantity_delta=item.quantity,
                    unit_cost=item.unit_cost,
                    purchase_item_id=item.id,
                    note=f"Bill #{invoice.invoice_number} ({invoice.supplier.name})",
                )
            )

        inventory_acc = _get_account(session, "1200")
        credit_code = paid_from_account_code or "2000"
        credit_acc = _get_account(session, credit_code)

        lines = [
            LedgerLine(
                account_id=inventory_acc.id,
                debit=invoice.subtotal,
                credit=Decimal("0.00"),
                note=f"Parts stock from Bill #{invoice.invoice_number}",
            ),
            LedgerLine(
                account_id=credit_acc.id,
                debit=Decimal("0.00"),
                credit=invoice.total_amount,
                note=f"Supplier Bill #{invoice.invoice_number} ({invoice.supplier.name})",
            ),
        ]

        if invoice.tax_amount > Decimal("0.00"):
            vat_acc = _get_account(session, "1400")
            lines.append(
                LedgerLine(
                    account_id=vat_acc.id,
                    debit=invoice.tax_amount,
                    credit=Decimal("0.00"),
                    note=f"Input VAT on Bill #{invoice.invoice_number}",
                )
            )

        entry = JournalEntry(
            entry_date=invoice.invoice_date,
            reference_type=ReferenceType.PURCHASE_INVOICE,
            reference_id=invoice.id,
            description=f"Posted Bill #{invoice.invoice_number} - {invoice.supplier.name}",
            lines=lines,
        )
        session.add(entry)

        invoice.status = InvoiceStatus.POSTED
        if paid_from_account_code:
            invoice.payment_status = PaymentStatus.PAID

        session.commit()
        return entry

    except Exception:
        session.rollback()
        raise


def consume_part_for_job(
    session: Session,
    job_id: uuid.UUID,
    part_id: uuid.UUID,
    quantity: Decimal,
    unit_sell_price: Decimal,
    note: Optional[str] = None,
) -> InventoryMovement:
    """Atomically deducts shelf stock for a vehicle job and posts COGS."""
    if quantity <= Decimal("0"):
        raise WorkshopRuleError("Quantity must be greater than 0.")
    if unit_sell_price < Decimal("0"):
        raise WorkshopRuleError("Selling price cannot be negative.")

    try:
        part = session.scalar(
            select(Part).where(Part.id == part_id).with_for_update()
        )
        if not part:
            raise WorkshopRuleError("Part not found.")

        job = session.scalar(select(VehicleJob).where(VehicleJob.id == job_id))
        if not job:
            raise WorkshopRuleError("Vehicle job not found.")
        if job.status not in (JobStatus.OPEN, JobStatus.IN_PROGRESS):
            raise WorkshopRuleError(
                f"Cannot add parts to Job #{job.job_number} (status is {job.status.value})."
            )

        on_hand = get_part_stock(session, part.id)
        if on_hand < quantity:
            raise InsufficientStockError(
                f"Insufficient stock for {part.sku}: "
                f"requested {quantity} {part.unit}, only {on_hand} {part.unit} on hand."
            )

        avg_cost = get_weighted_avg_cost(session, part.id)
        cost_total = (quantity * avg_cost).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)

        movement = InventoryMovement(
            part_id=part.id,
            movement_type=MovementType.JOB_OUT,
            quantity_delta=-quantity,
            unit_cost=avg_cost,
            unit_sell_price=unit_sell_price,
            vehicle_job_id=job.id,
            note=note or f"Used on {job.job_number} ({job.vehicle_plate})",
        )
        session.add(movement)

        if cost_total > Decimal("0.00"):
            cogs_acc = _get_account(session, "5000")
            inventory_acc = _get_account(session, "1200")

            entry = JournalEntry(
                entry_date=date.today(),
                reference_type=ReferenceType.VEHICLE_JOB,
                reference_id=job.id,
                description=f"Part {part.sku} x{quantity} installed on {job.job_number}",
                lines=[
                    LedgerLine(
                        account_id=cogs_acc.id,
                        debit=cost_total,
                        credit=Decimal("0.00"),
                        note=f"{quantity} {part.unit} @ {avg_cost} avg cost",
                    ),
                    LedgerLine(
                        account_id=inventory_acc.id,
                        debit=Decimal("0.00"),
                        credit=cost_total,
                        note=f"Removed from shelf for {job.job_number}",
                    ),
                ],
            )
            session.add(entry)

        session.commit()
        return movement

    except Exception:
        session.rollback()
        raise


def close_vehicle_job(
    session: Session,
    job_id: uuid.UUID,
    payment_account_code: str = "1000",
    final_labor_charge: Optional[Decimal] = None,
) -> JobInvoiceSummary:
    """
    Atomically invoices and closes a vehicle repair job:
      1. Locks the VehicleJob row to prevent double-billing.
      2. Sums all JOB_OUT parts revenue and COGS attached to the job.
      3. Posts a balanced revenue JournalEntry (Cash/Bank/Receivable vs Parts + Labor Revenue).
      4. Marks the job INVOICED with closed_at timestamp and returns exact profit metrics.
    """
    if payment_account_code not in ALLOWED_SETTLEMENT_ACCOUNTS:
        raise WorkshopRuleError(
            f"Invalid payment account '{payment_account_code}'. "
            f"Use one of {ALLOWED_SETTLEMENT_ACCOUNTS}."
        )

    try:
        job = session.scalar(
            select(VehicleJob).where(VehicleJob.id == job_id).with_for_update()
        )
        if not job:
            raise WorkshopRuleError("Vehicle job not found.")
        if job.status in (JobStatus.INVOICED, JobStatus.CANCELLED):
            raise WorkshopRuleError(
                f"Job #{job.job_number} cannot be closed (status is {job.status.value})."
            )

        if final_labor_charge is not None:
            if final_labor_charge < Decimal("0.00"):
                raise WorkshopRuleError("Labor charge cannot be negative.")
            job.labor_charge = final_labor_charge

        # Sum parts billed and cost basis from all JOB_OUT movements on this job
        job_parts = session.scalars(
            select(InventoryMovement).where(
                InventoryMovement.vehicle_job_id == job.id,
                InventoryMovement.movement_type == MovementType.JOB_OUT,
            )
        ).all()

        parts_revenue = Decimal("0.00")
        parts_cogs = Decimal("0.00")
        for m in job_parts:
            qty_used = -m.quantity_delta  # JOB_OUT deltas are negative
            if m.unit_sell_price is None:
                raise WorkshopRuleError(
                    f"Inventory movement {m.id} is missing unit_sell_price."
                )
            parts_revenue += qty_used * m.unit_sell_price
            parts_cogs += qty_used * m.unit_cost

        parts_revenue = parts_revenue.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        parts_cogs = parts_cogs.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        labor_revenue = job.labor_charge.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        total_billed = (parts_revenue + labor_revenue).quantize(
            TWO_PLACES, rounding=ROUND_HALF_UP
        )

        if total_billed <= Decimal("0.00"):
            raise WorkshopRuleError(
                f"Cannot invoice Job #{job.job_number} with 0.00 total billing."
            )

        # Build balanced revenue JournalEntry (skip zero-value revenue lines)
        settlement_acc = _get_account(session, payment_account_code)
        lines = [
            LedgerLine(
                account_id=settlement_acc.id,
                debit=total_billed,
                credit=Decimal("0.00"),
                note=f"Customer billing for {job.job_number} ({job.vehicle_plate})",
            )
        ]

        if parts_revenue > Decimal("0.00"):
            parts_rev_acc = _get_account(session, "4000")
            lines.append(
                LedgerLine(
                    account_id=parts_rev_acc.id,
                    debit=Decimal("0.00"),
                    credit=parts_revenue,
                    note=f"Parts billed on {job.job_number}",
                )
            )

        if labor_revenue > Decimal("0.00"):
            labor_rev_acc = _get_account(session, "4100")
            lines.append(
                LedgerLine(
                    account_id=labor_rev_acc.id,
                    debit=Decimal("0.00"),
                    credit=labor_revenue,
                    note=f"Labor charge on {job.job_number}",
                )
            )

        entry = JournalEntry(
            entry_date=date.today(),
            reference_type=ReferenceType.VEHICLE_JOB,
            reference_id=job.id,
            description=f"Invoiced {job.job_number} ({job.vehicle_plate}) - {job.customer_name}",
            lines=lines,
        )
        session.add(entry)

        job.status = JobStatus.INVOICED
        job.closed_at = datetime.now(timezone.utc)

        session.commit()

        gross_profit = (total_billed - parts_cogs).quantize(
            TWO_PLACES, rounding=ROUND_HALF_UP
        )
        profit_margin_pct = (
            (gross_profit / total_billed) * Decimal("100")
        ).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)

        return JobInvoiceSummary(
            job_number=job.job_number,
            parts_revenue=parts_revenue,
            labor_revenue=labor_revenue,
            total_billed=total_billed,
            parts_cogs=parts_cogs,
            gross_profit=gross_profit,
            profit_margin_pct=profit_margin_pct,
            journal_entry_id=entry.id,
        )

    except Exception:
        session.rollback()
        raise
