from fastapi import APIRouter, Depends, File, UploadFile, Form, HTTPException
from sqlalchemy.orm import Session

from backend.data.db import get_db
from backend.data.repositories.company_repo import get_company
from backend.data.repositories.tb_repo import upsert_tb_rows
from backend.data.repositories.bank_repo import insert_bank_lines, clear_bank_lines
from backend.data.repositories.tx_repo import insert_transactions, clear_transactions
from backend.api.schemas.common import APIResponse

from backend.services.ingest.parsers.tally_tb_parser import parse_trial_balance_csv
from backend.services.ingest.parsers.bank_csv_parser import parse_bank_statement_csv
from backend.services.ingest.parsers.book_tx_parser import parse_book_transactions_csv
from backend.services.ingest.normalizer import normalize_tb_rows
from backend.services.ingest.validators import validate_trial_balance

router = APIRouter()

@router.post("/trial-balance", response_model=APIResponse)
async def ingest_trial_balance(
    company_id: str = Form(...),
    fy: str = Form(...),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    company = get_company(db, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Company not found")

    content = await file.read()
    parsed = parse_trial_balance_csv(content)
    normalized = normalize_tb_rows(parsed)
    ok, warnings = validate_trial_balance(normalized)
    if not ok:
        return APIResponse(ok=False, error="Invalid trial balance", data={"warnings": warnings})

    inserted, updated = upsert_tb_rows(db, company_id, fy, normalized)
    return APIResponse(ok=True, data={"company_id": company_id, "fy": fy, "inserted": inserted, "updated": updated, "warnings": warnings})

@router.post("/bank-statement", response_model=APIResponse)
async def ingest_bank_statement(
    company_id: str = Form(...),
    fy: str = Form(...),
    account_name: str = Form("Bank"),
    replace: bool = Form(True),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    company = get_company(db, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Company not found")

    content = await file.read()
    rows = parse_bank_statement_csv(content)

    cleared = 0
    if replace:
        cleared = clear_bank_lines(db, company_id, fy, account_name=account_name)

    inserted = insert_bank_lines(db, company_id, fy, account_name, rows)
    return APIResponse(ok=True, data={"company_id": company_id, "fy": fy, "account_name": account_name, "cleared": cleared, "inserted": inserted})

@router.post("/book-transactions", response_model=APIResponse)
async def ingest_book_transactions(
    company_id: str = Form(...),
    fy: str = Form(...),
    account_name: str = Form("Bank"),
    replace: bool = Form(True),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    company = get_company(db, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Company not found")

    content = await file.read()
    rows = parse_book_transactions_csv(content)

    cleared = 0
    if replace:
        cleared = clear_transactions(db, company_id, fy, account_name=account_name)

    inserted = insert_transactions(db, company_id, fy, account_name, rows)
    return APIResponse(ok=True, data={"company_id": company_id, "fy": fy, "account_name": account_name, "cleared": cleared, "inserted": inserted})
