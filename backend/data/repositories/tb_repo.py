from __future__ import annotations
from sqlalchemy.orm import Session
from backend.data.models.tb_row import TrialBalanceRow

def upsert_tb_rows(db: Session, company_id: str, fy: str, rows: list[dict]) -> tuple[int, int]:
    inserted = 0
    updated = 0
    for r in rows:
        ledger = (r.get("ledger_name") or "").strip()
        if not ledger:
            continue

        existing = (
            db.query(TrialBalanceRow)
            .filter(TrialBalanceRow.company_id == company_id, TrialBalanceRow.fy == fy, TrialBalanceRow.ledger_name == ledger)
            .first()
        )
        if existing:
            for k, v in r.items():
                if hasattr(existing, k):
                    setattr(existing, k, v)
            updated += 1
        else:
            obj = TrialBalanceRow(company_id=company_id, fy=fy, **r)
            db.add(obj)
            inserted += 1
    db.commit()
    return inserted, updated

def list_tb_rows(db: Session, company_id: str, fy: str) -> list[TrialBalanceRow]:
    return (
        db.query(TrialBalanceRow)
        .filter(TrialBalanceRow.company_id == company_id, TrialBalanceRow.fy == fy)
        .all()
    )
