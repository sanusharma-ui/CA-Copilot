# CA Copilot — AI Chartered Accountant Assistant (Backend + Frontend)

A tool-calling AI assistant for accounting workflows:
- Deterministic engines (Normalization, Reconciliation, Financials, Rules, Analytics)
- Groq LLM as a “cover layer” (human-like explanation + tool orchestration)
- SQLite storage (no paid DB required)
- React frontend dashboard + chat UI (workspace, uploads, engines, reports, mappings)

> ⚠️ Disclaimer: This system generates drafts and insights. Always review outputs with a qualified professional before filing/signing.

---

## Tech Stack

**Backend**
- FastAPI (Python)
- SQLite (local DB file)
- Groq SDK (LLM)
- Deterministic engines + audit trail

**Frontend**
- React
- Minimal single-page app (App.js + Chat.css)
- Workspace modal: company/FY, uploads, engines, reports, mappings

---

## Repo Structure (suggested)

```txt
/
  backend/
  frontend/
Quickstart (Backend)
1) Create venv + install
cd backend
python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS/Linux:
source .venv/bin/activate

pip install -r requirements.txt
2) Environment variables

Create .env file in backend/:

GROQ_API_KEY=your_groq_api_key_here
# Optional:
# REDIS_URL=...
# HIGH_TRAFFIC=false
3) Run backend
uvicorn backend.app:app --reload --port 8000

Backend docs:

http://localhost:8000/docs

Quickstart (Frontend)
1) Install
cd frontend
npm install
2) Set backend URL

Create frontend/.env:

REACT_APP_BACKEND_URL=http://localhost:8000
3) Run frontend
npm start

Frontend:

http://localhost:3000

Basic Usage Flow

Open frontend → click Workspace

Create/select a Company

Set FY (example: 2024-25)

Upload:

Trial Balance CSV (minimum)

Bank statement CSV (optional, for reconciliation)

Books transactions CSV (optional, for reconciliation)

Run engines:

Run all (recommended)

Ask questions in chat:

“FY 2024-25 ka profit kitna hai?”

“Operating expenses kitna hai?”

“Top red flags kya hain?”

“Bank mismatch dikhao”

CSV Formats (minimum)
Trial Balance CSV

Columns:

Ledger

Opening Dr, Opening Cr

Debit, Credit

Closing Dr, Closing Cr

Bank Statement CSV

Columns:

Date (YYYY-MM-DD)

Narration

Debit, Credit

Balance (optional)

Books Transactions CSV (for bank vs books recon)

Columns:

Date (YYYY-MM-DD)

Narration

Direction (debit or credit)

Amount

Ref (optional)

Key Endpoints
Companies

GET /companies

POST /companies

Ingest

POST /ingest/trial-balance

POST /ingest/bank-statement

POST /ingest/book-transactions

Engines

GET /engine/list

POST /engine/run

Reports

GET /reports/latest?company_id=...&fy=...&engine_name=...

Mappings

GET /mappings?company_id=...

POST /mappings/update

Chat (LLM orchestrator)

POST /chat
Payload:

{
  "message": "profit kitna hai?",
  "company_id": "your-company-id",
  "fy": "2024-25"
}

