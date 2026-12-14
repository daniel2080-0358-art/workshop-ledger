# Workshop Ledger — Auto Workshop Inventory & Double-Entry Accounting

A full-stack inventory, procurement, and double-entry bookkeeping system built for a real family-owned auto repair workshop. Designed around strict financial and inventory invariants enforced at both the PostgreSQL engine and service-layer levels.

- **Live Demo:** *(Add your Render URL here after deployment)*
- **Interactive API Docs:** `/docs` (OpenAPI / Swagger UI)

---

## Core Engineering Highlights

- **Database-Enforced Double-Entry Integrity:** A PostgreSQL `DEFERRABLE INITIALLY DEFERRED` constraint trigger on `ledger_lines` validates every `JournalEntry` at `COMMIT` time, rejecting unbalanced entries (`SUM(debit) != SUM(credit)`) or single-line entries even if application code has a bug.
- **Append-Only Inventory Ledger:** Stock is never overwritten in place. Every supplier receipt (`PURCHASE_IN`) and vehicle installation (`JOB_OUT`) appends an immutable row to `inventory_movements`, computing live stock via `SUM(quantity_delta)` and exact COGS via Weighted Average Cost (WAC).
- **Concurrency & Race-Condition Guards:** Critical service functions acquire row-level locks (`SELECT ... FOR UPDATE`) on parent `Part`, `PurchaseInvoice`, and `VehicleJob` rows to prevent negative stock, double-posting bills, or double-billing jobs under concurrent requests.
- **Exact Financial Arithmetic:** All monetary values (`Numeric(14, 2)`) and fractional consumables like engine oil (`Numeric(10, 3)`) use Python `Decimal` end-to-end to eliminate floating-point rounding drift.
- **Zero-Pollution Integration Testing:** Pytest runs directly against PostgreSQL using SQLAlchemy 2.0 nested savepoints (`join_transaction_mode="create_savepoint"`), testing real constraints and triggers before rolling back every test transaction cleanly.

---

## Tech Stack

| Layer | Technology |
|---|---|
| **Backend API** | FastAPI, Pydantic v2, Uvicorn |
| **ORM & Database** | SQLAlchemy 2.0, PostgreSQL (Neon), `psycopg` v3 |
| **Frontend UI** | Single-page dashboard (Tailwind CSS + Vanilla JS) served by FastAPI |
| **Testing** | Pytest with transactional rollback fixtures |

---

## Project Structure

```text
workshop-ledger/
├── db.py                         # SQLAlchemy engine & SessionLocal setup
├── models.py                     # 9 relational tables, enums, check & unique constraints
├── init_db.py                    # Idempotent schema sync, trigger installer & account seeder
├── services.py                   # Atomic transactional business logic (post bill, consume part, close job)
├── schemas.py                    # Pydantic v2 request/response validation contracts
├── main.py                       # FastAPI routes, dependency injection & HTTP error mapping
├── static/
│   ├── index.html                # Workshop dashboard UI (Inventory, Jobs, Trial Balance)
│   └── app.js                    # API client & live UI state management
├── tests/
│   ├── conftest.py               # Savepoint-isolated PostgreSQL test fixture
│   └── test_workshop_ledger.py   # Lifecycle, negative-stock & balance-trigger tests
├── pytest.ini
├── requirements.txt
└── .env.example
```

---

## Key API Endpoints

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` / `POST` | `/suppliers` | List or register parts suppliers (with credit terms) |
| `GET` / `POST` | `/parts` | Catalog SKUs with live `stock_on_hand` and `weighted_avg_cost` |
| `POST` | `/invoices` | Stage a supplier bill (supports unmatched OCR lines as `DRAFT_OCR`) |
| `POST` | `/invoices/{id}/post` | Atomically add shelf stock, split Input VAT, and post balanced ledger lines |
| `GET` / `POST` | `/jobs` | Open and track customer vehicle repair cards |
| `POST` | `/jobs/{id}/consume-part` | Install parts on a job (409 negative-stock guard + automatic COGS entry) |
| `POST` | `/jobs/{id}/close` | Bill parts + labor, lock job as `INVOICED`, and return Gross Profit & Margin % |
| `GET` | `/reports/trial-balance` | Live Trial Balance across all accounts with balance verification flag |

---

## Local Setup

1. **Clone & create a virtual environment:**
```bash
git clone <YOUR_GITHUB_REPO_URL>
cd workshop-ledger
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

2. **Configure environment variables:**
```bash
cp .env.example .env
# Paste your Neon PostgreSQL connection string into .env
```

3. **Initialize schema, deferred trigger & starter accounts:**
```bash
python init_db.py
```

4. **Run the automated test suite:**
```bash
python -m pytest -v
```

5. **Start the app:**
```bash
uvicorn main:app --reload
```

Open `http://127.0.0.1:8000` for the dashboard or `http://127.0.0.1:8000/docs` for Swagger UI.
