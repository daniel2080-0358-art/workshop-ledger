import uuid
from pathlib import Path
from contextlib import asynccontextmanager
from decimal import Decimal, ROUND_HALF_UP
from typing import Generator, List

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from db import SessionLocal
from init_db import init_db
from models import (
    Account,
    InvoiceStatus,
    JobStatus,
    LedgerLine,
    Part,
    PaymentStatus,
    PurchaseInvoice,
    PurchaseInvoiceItem,
    Supplier,
    VehicleJob,
)
from schemas import (
    CloseJobRequest,
    ConsumePartRequest,
    InventoryMovementResponse,
    JobInvoiceSummaryResponse,
    PartCreate,
    PartResponse,
    PostInvoiceRequest,
    PostInvoiceResponse,
    PurchaseInvoiceCreate,
    PurchaseInvoiceResponse,
    SupplierCreate,
    SupplierResponse,
    TrialBalanceResponse,
    TrialBalanceRow,
    VehicleJobCreate,
    VehicleJobResponse,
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

TWO_PLACES = Decimal("0.01")


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="Workshop Ledger API",
    description="Inventory, procurement, and double-entry bookkeeping API for an auto repair workshop.",
    version="1.0.0",
    lifespan=lifespan,
)

STATIC_DIR = Path(__file__).parent / "static"
STATIC_DIR.mkdir(exist_ok=True)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")



# ---------------------------------------------------------------------------
# Dependency Injection & Centralized Exception Handlers
# ---------------------------------------------------------------------------

def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


@app.exception_handler(InsufficientStockError)
async def handle_insufficient_stock(request: Request, exc: InsufficientStockError):
    return JSONResponse(
        status_code=status.HTTP_409_CONFLICT,
        content={"detail": str(exc)},
    )


@app.exception_handler(WorkshopRuleError)
async def handle_workshop_rule(request: Request, exc: WorkshopRuleError):
    return JSONResponse(
        status_code=status.HTTP_400_BAD_REQUEST,
        content={"detail": str(exc)},
    )


@app.exception_handler(IntegrityError)
async def handle_integrity_error(request: Request, exc: IntegrityError):
    return JSONResponse(
        status_code=status.HTTP_409_CONFLICT,
        content={"detail": "Database conflict: duplicate unique value or invalid foreign key."},
    )


# ---------------------------------------------------------------------------
# Health Check
# ---------------------------------------------------------------------------

@app.get("/", include_in_schema=False)
def serve_dashboard():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health", tags=["System"])
def health_check():
    return {"status": "ok"}


# ---------------------------------------------------------------------------
# 1. Catalog (Suppliers & Parts)
# ---------------------------------------------------------------------------

@app.post(
    "/suppliers",
    response_model=SupplierResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["Catalog"],
)
def create_supplier(payload: SupplierCreate, db: Session = Depends(get_db)):
    supplier = Supplier(**payload.model_dump())
    db.add(supplier)
    db.commit()
    db.refresh(supplier)
    return supplier


@app.get("/suppliers", response_model=List[SupplierResponse], tags=["Catalog"])
def list_suppliers(db: Session = Depends(get_db)):
    return db.scalars(select(Supplier).order_by(Supplier.name)).all()


@app.post(
    "/parts",
    response_model=PartResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["Catalog"],
)
def create_part(payload: PartCreate, db: Session = Depends(get_db)):
    part = Part(**payload.model_dump())
    db.add(part)
    db.commit()
    db.refresh(part)
    return PartResponse.model_validate(part)


@app.get("/parts", response_model=List[PartResponse], tags=["Catalog"])
def list_parts(db: Session = Depends(get_db)):
    parts = db.scalars(select(Part).order_by(Part.sku)).all()
    results = []
    for p in parts:
        item = PartResponse.model_validate(p)
        item.stock_on_hand = get_part_stock(db, p.id)
        item.weighted_avg_cost = get_weighted_avg_cost(db, p.id)
        results.append(item)
    return results


# ---------------------------------------------------------------------------
# 2. Procurement (Purchase Invoices)
# ---------------------------------------------------------------------------

@app.post(
    "/invoices",
    response_model=PurchaseInvoiceResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["Procurement"],
)
def create_purchase_invoice(
    payload: PurchaseInvoiceCreate, db: Session = Depends(get_db)
):
    supplier = db.scalar(select(Supplier).where(Supplier.id == payload.supplier_id))
    if not supplier:
        raise HTTPException(status_code=404, detail="Supplier not found.")

    item_models = []
    subtotal = Decimal("0.00")
    all_matched = True

    for line in payload.items:
        if line.part_id is None:
            all_matched = False
        line_total = (line.quantity * line.unit_cost).quantize(
            TWO_PLACES, rounding=ROUND_HALF_UP
        )
        subtotal += line_total
        item_models.append(
            PurchaseInvoiceItem(
                part_id=line.part_id,
                raw_description=line.raw_description,
                quantity=line.quantity,
                unit_cost=line.unit_cost,
                line_total=line_total,
            )
        )

    subtotal = subtotal.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    tax_amount = payload.tax_amount.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    total_amount = (subtotal + tax_amount).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)

    invoice = PurchaseInvoice(
        supplier_id=payload.supplier_id,
        invoice_number=payload.invoice_number,
        invoice_date=payload.invoice_date,
        status=InvoiceStatus.VERIFIED if all_matched else InvoiceStatus.DRAFT_OCR,
        payment_status=PaymentStatus.UNPAID,
        subtotal=subtotal,
        tax_amount=tax_amount,
        total_amount=total_amount,
        items=item_models,
    )
    db.add(invoice)
    db.commit()
    db.refresh(invoice)
    return invoice


@app.get(
    "/invoices/{invoice_id}",
    response_model=PurchaseInvoiceResponse,
    tags=["Procurement"],
)
def get_purchase_invoice(invoice_id: uuid.UUID, db: Session = Depends(get_db)):
    invoice = db.scalar(
        select(PurchaseInvoice).where(PurchaseInvoice.id == invoice_id)
    )
    if not invoice:
        raise HTTPException(status_code=404, detail="Purchase invoice not found.")
    return invoice


@app.post(
    "/invoices/{invoice_id}/post",
    response_model=PostInvoiceResponse,
    tags=["Procurement"],
)
def post_invoice_endpoint(
    invoice_id: uuid.UUID,
    payload: PostInvoiceRequest = PostInvoiceRequest(),
    db: Session = Depends(get_db),
):
    entry = post_purchase_invoice(
        db,
        invoice_id=invoice_id,
        paid_from_account_code=payload.paid_from_account_code,
    )
    return PostInvoiceResponse(
        invoice_id=invoice_id,
        status=InvoiceStatus.POSTED,
        journal_entry_id=entry.id,
        description=entry.description,
    )


# ---------------------------------------------------------------------------
# 3. Workshop Repair Jobs
# ---------------------------------------------------------------------------

@app.post(
    "/jobs",
    response_model=VehicleJobResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["Workshop Jobs"],
)
def create_vehicle_job(payload: VehicleJobCreate, db: Session = Depends(get_db)):
    job = VehicleJob(**payload.model_dump(), status=JobStatus.IN_PROGRESS)
    db.add(job)
    db.commit()
    db.refresh(job)
    return job


@app.get("/jobs", response_model=List[VehicleJobResponse], tags=["Workshop Jobs"])
def list_vehicle_jobs(db: Session = Depends(get_db)):
    return db.scalars(
        select(VehicleJob).order_by(VehicleJob.created_at.desc())
    ).all()


@app.post(
    "/jobs/{job_id}/consume-part",
    response_model=InventoryMovementResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["Workshop Jobs"],
)
def consume_part_endpoint(
    job_id: uuid.UUID,
    payload: ConsumePartRequest,
    db: Session = Depends(get_db),
):
    return consume_part_for_job(
        db,
        job_id=job_id,
        part_id=payload.part_id,
        quantity=payload.quantity,
        unit_sell_price=payload.unit_sell_price,
        note=payload.note,
    )


@app.post(
    "/jobs/{job_id}/close",
    response_model=JobInvoiceSummaryResponse,
    tags=["Workshop Jobs"],
)
def close_job_endpoint(
    job_id: uuid.UUID,
    payload: CloseJobRequest = CloseJobRequest(),
    db: Session = Depends(get_db),
):
    return close_vehicle_job(
        db,
        job_id=job_id,
        payment_account_code=payload.payment_account_code,
        final_labor_charge=payload.final_labor_charge,
    )


# ---------------------------------------------------------------------------
# 4. Accounting Reports
# ---------------------------------------------------------------------------

@app.get(
    "/reports/trial-balance",
    response_model=TrialBalanceResponse,
    tags=["Accounting"],
)
def get_trial_balance(db: Session = Depends(get_db)):
    rows = db.execute(
        select(
            Account.code,
            Account.name,
            Account.account_type,
            func.coalesce(func.sum(LedgerLine.debit), 0),
            func.coalesce(func.sum(LedgerLine.credit), 0),
        )
        .outerjoin(LedgerLine, Account.id == LedgerLine.account_id)
        .group_by(Account.id, Account.code, Account.name, Account.account_type)
        .order_by(Account.code)
    ).all()

    account_rows = []
    grand_debit = Decimal("0.00")
    grand_credit = Decimal("0.00")

    for code, name, acc_type, deb, cred in rows:
        deb = Decimal(deb).quantize(TWO_PLACES)
        cred = Decimal(cred).quantize(TWO_PLACES)
        grand_debit += deb
        grand_credit += cred
        account_rows.append(
            TrialBalanceRow(
                code=code,
                name=name,
                account_type=acc_type.value,
                total_debit=deb,
                total_credit=cred,
            )
        )

    return TrialBalanceResponse(
        is_balanced=(grand_debit == grand_credit),
        grand_total_debit=grand_debit,
        grand_total_credit=grand_credit,
        accounts=account_rows,
    )
