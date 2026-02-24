from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from backend.data.db import get_db
from backend.data.repositories.company_repo import get_company
from backend.data.repositories.mapping_repo import list_mappings, upsert_mapping
from backend.api.schemas.common import APIResponse
from backend.api.schemas.mappings import MappingUpdateRequest

router = APIRouter()

@router.get("", response_model=APIResponse)
def list_all(company_id: str = Query(...), db: Session = Depends(get_db)):
    company = get_company(db, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Company not found")

    items = list_mappings(db, company_id)
    return APIResponse(ok=True, data=[{
        "ledger_name": m.ledger_name,
        "category": m.category,
        "account_type": m.account_type,
        "confidence": m.confidence,
        "updated_by": m.updated_by,
        "updated_at": m.updated_at.isoformat(),
    } for m in items])

@router.post("/update", response_model=APIResponse)
def update(req: MappingUpdateRequest, db: Session = Depends(get_db)):
    company = get_company(db, req.company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Company not found")

    m = upsert_mapping(
        db,
        req.company_id,
        req.ledger_name.strip(),
        req.category.strip(),
        req.account_type.strip().lower(),
        float(req.confidence or 1.0),
        updated_by=req.updated_by or "manual"
    )
    return APIResponse(ok=True, data={
        "ledger_name": m.ledger_name,
        "category": m.category,
        "account_type": m.account_type,
        "confidence": m.confidence,
        "updated_by": m.updated_by,
        "updated_at": m.updated_at.isoformat(),
    })
