from __future__ import annotations
from sqlalchemy.orm import Session
from backend.data.models.mapping import LedgerMapping

def get_mapping(db: Session, company_id: str, ledger_name: str) -> LedgerMapping | None:
    return db.query(LedgerMapping).filter(LedgerMapping.company_id == company_id, LedgerMapping.ledger_name == ledger_name).first()

def upsert_mapping(db: Session, company_id: str, ledger_name: str, category: str, account_type: str, confidence: float, updated_by: str = "engine") -> LedgerMapping:
    obj = get_mapping(db, company_id, ledger_name)
    if obj:
        obj.category = category
        obj.account_type = account_type
        obj.confidence = float(confidence or 0.0)
        obj.updated_by = updated_by
    else:
        obj = LedgerMapping(
            company_id=company_id,
            ledger_name=ledger_name,
            category=category,
            account_type=account_type,
            confidence=float(confidence or 0.0),
            updated_by=updated_by,
        )
        db.add(obj)
    db.commit()
    db.refresh(obj)
    return obj

def list_mappings(db: Session, company_id: str) -> list[LedgerMapping]:
    return db.query(LedgerMapping).filter(LedgerMapping.company_id == company_id).all()
