import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field

from models import InvoiceStatus, JobStatus, MovementType, PaymentStatus


# ---------------------------------------------------------------------------
# Suppliers
# ---------------------------------------------------------------------------

class SupplierCreate(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    phone: Optional[str] = Field(default=None, max_length=30)
    address: Optional[str] = None
    credit_days: int = Field(default=0, ge=0)


class SupplierResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    phone: Optional[str]
    address: Optional[str]
    credit_days: int
    is_active: bool
    created_at: datetime


# ---------------------------------------------------------------------------
# Parts Catalog (with live stock & weighted avg cost)
# ---------------------------------------------------------------------------

class PartCreate(BaseModel):
    sku: str = Field(min_length=1, max_length=64)
    canonical_name: str = Field(min_length=1, max_length=200)
    category: str = Field(min_length=1, max_length=80)
    vehicle_compatibility: Optional[str] = Field(default=None, max_length=200)
    unit: str = Field(default="pcs", min_length=1, max_length=20)
    reorder_level: Decimal = Field(default=Decimal("2.000"), ge=0)
    default_markup_pct: Decimal = Field(default=Decimal("20.00"), ge=0)


class PartResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    sku: str
    canonical_name: str
    category: str
    vehicle_compatibility: Optional[str]
    unit: str
    reorder_level: Decimal
    default_markup_pct: Decimal
    stock_on_hand: Decimal = Decimal("0.000")
    weighted_avg_cost: Decimal = Decimal("0.00")
    created_at: datetime


# ---------------------------------------------------------------------------
# Purchase Invoices (Procurement)
# ---------------------------------------------------------------------------

class PurchaseInvoiceItemCreate(BaseModel):
    part_id: Optional[uuid.UUID] = None
    raw_description: str = Field(min_length=1, max_length=255)
    quantity: Decimal = Field(gt=0)
    unit_cost: Decimal = Field(ge=0)


class PurchaseInvoiceItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    part_id: Optional[uuid.UUID]
    raw_description: str
    quantity: Decimal
    unit_cost: Decimal
    line_total: Decimal
    price_anomaly_flag: bool


class PurchaseInvoiceCreate(BaseModel):
    supplier_id: uuid.UUID
    invoice_number: str = Field(min_length=1, max_length=80)
    invoice_date: date
    tax_amount: Decimal = Field(default=Decimal("0.00"), ge=0)
    items: List[PurchaseInvoiceItemCreate] = Field(min_length=1)


class PurchaseInvoiceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    supplier_id: uuid.UUID
    invoice_number: str
    invoice_date: date
    status: InvoiceStatus
    payment_status: PaymentStatus
    subtotal: Decimal
    tax_amount: Decimal
    total_amount: Decimal
    created_at: datetime
    items: List[PurchaseInvoiceItemResponse]


class PostInvoiceRequest(BaseModel):
    paid_from_account_code: Optional[str] = Field(
        default=None,
        description="Leave null for Accounts Payable (2000), or pass '1000' (Cash) / '1100' (Bank).",
    )


class PostInvoiceResponse(BaseModel):
    invoice_id: uuid.UUID
    status: InvoiceStatus
    journal_entry_id: uuid.UUID
    description: str


# ---------------------------------------------------------------------------
# Vehicle Jobs & Part Consumption
# ---------------------------------------------------------------------------

class VehicleJobCreate(BaseModel):
    job_number: str = Field(min_length=1, max_length=40)
    vehicle_plate: str = Field(min_length=1, max_length=30)
    vehicle_model: str = Field(min_length=1, max_length=100)
    customer_name: str = Field(min_length=1, max_length=120)
    customer_phone: Optional[str] = Field(default=None, max_length=30)
    labor_charge: Decimal = Field(default=Decimal("0.00"), ge=0)
    notes: Optional[str] = None


class VehicleJobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    job_number: str
    vehicle_plate: str
    vehicle_model: str
    customer_name: str
    customer_phone: Optional[str]
    status: JobStatus
    labor_charge: Decimal
    notes: Optional[str]
    created_at: datetime
    closed_at: Optional[datetime]


class ConsumePartRequest(BaseModel):
    part_id: uuid.UUID
    quantity: Decimal = Field(gt=0)
    unit_sell_price: Decimal = Field(ge=0)
    note: Optional[str] = Field(default=None, max_length=255)


class InventoryMovementResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    part_id: uuid.UUID
    movement_type: MovementType
    quantity_delta: Decimal
    unit_cost: Decimal
    unit_sell_price: Optional[Decimal]
    vehicle_job_id: Optional[uuid.UUID]
    note: Optional[str]
    created_at: datetime


class CloseJobRequest(BaseModel):
    payment_account_code: str = Field(
        default="1000",
        description="1000 = Cash, 1100 = Bank, 1300 = Accounts Receivable",
    )
    final_labor_charge: Optional[Decimal] = Field(default=None, ge=0)


class JobInvoiceSummaryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    job_number: str
    parts_revenue: Decimal
    labor_revenue: Decimal
    total_billed: Decimal
    parts_cogs: Decimal
    gross_profit: Decimal
    profit_margin_pct: Decimal
    journal_entry_id: uuid.UUID


# ---------------------------------------------------------------------------
# Accounting Reports
# ---------------------------------------------------------------------------

class TrialBalanceRow(BaseModel):
    code: str
    name: str
    account_type: str
    total_debit: Decimal
    total_credit: Decimal


class TrialBalanceResponse(BaseModel):
    is_balanced: bool
    grand_total_debit: Decimal
    grand_total_credit: Decimal
    accounts: List[TrialBalanceRow]
