from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
import json

from backend.data.db import get_db
from backend.data.repositories.company_repo import get_company
from backend.data.repositories.run_repo import save_engine_run
from backend.data.models.tb_row import TrialBalanceRow
from backend.data.models.bank_line import BankLine
from backend.data.models.transaction import BookTransaction
from backend.data.models.mapping import LedgerMapping
from backend.engines.context import EngineContext
from backend.engines.registry import get_engine, list_engines
from backend.utils.hashing import stable_hash
from backend.api.schemas.common import APIResponse
from backend.api.schemas.engine import EngineRunRequest

router = APIRouter()

@router.get("/list", response_model=APIResponse)
def list_all():
    return APIResponse(ok=True, data={"engines": list_engines()})

def _make_input_hash(db: Session, company_id: str, fy: str) -> str:
    tb_count = db.query(TrialBalanceRow).filter(TrialBalanceRow.company_id == company_id, TrialBalanceRow.fy == fy).count()
    bank_count = db.query(BankLine).filter(BankLine.company_id == company_id, BankLine.fy == fy).count()
    tx_count = db.query(BookTransaction).filter(BookTransaction.company_id == company_id, BookTransaction.fy == fy).count()
    map_count = db.query(LedgerMapping).filter(LedgerMapping.company_id == company_id).count()
    return stable_hash({"tb": tb_count, "bank": bank_count, "tx": tx_count, "maps": map_count, "fy": fy})

@router.post("/run", response_model=APIResponse)
def run_engine(req: EngineRunRequest, db: Session = Depends(get_db)):
    company = get_company(db, req.company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Company not found")

    try:
        engine = get_engine(req.engine_name)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Unknown engine: {req.engine_name}")

    ctx = EngineContext(db=db, company_id=req.company_id, fy=req.fy)
    result = engine.run(ctx, **(req.params or {}))

    if result.ok:
        input_hash = _make_input_hash(db, req.company_id, req.fy)
        out_json = json.dumps(result.data, ensure_ascii=False, default=str)
        save_engine_run(db, req.company_id, req.fy, req.engine_name, input_hash, out_json)

    return APIResponse(ok=result.ok, data={
        "engine_name": result.name,
        "ok": result.ok,
        "data": result.data,
        "warnings": result.warnings,
        "errors": result.errors,
    })
