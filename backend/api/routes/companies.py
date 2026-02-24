from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from backend.data.db import get_db
from backend.data.repositories.company_repo import create_company, list_companies, get_company
from backend.api.schemas.common import APIResponse
from backend.api.schemas.companies import CompanyCreateRequest

router = APIRouter()

@router.post("", response_model=APIResponse)
def create(req: CompanyCreateRequest, db: Session = Depends(get_db)):
    c = create_company(db, req.name.strip())
    return APIResponse(ok=True, data={"id": c.id, "name": c.name, "created_at": c.created_at.isoformat()})

@router.get("", response_model=APIResponse)
def list_all(db: Session = Depends(get_db)):
    items = list_companies(db)
    return APIResponse(ok=True, data=[{"id": c.id, "name": c.name, "created_at": c.created_at.isoformat()} for c in items])

@router.get("/{company_id}", response_model=APIResponse)
def get_one(company_id: str, db: Session = Depends(get_db)):
    c = get_company(db, company_id)
    if not c:
        raise HTTPException(status_code=404, detail="Company not found")
    return APIResponse(ok=True, data={"id": c.id, "name": c.name, "created_at": c.created_at.isoformat()})
