from __future__ import annotations
from sqlalchemy.orm import Session
from backend.data.models.bank_line import BankLine

def insert_bank_lines(db: Session, company_id: str, fy: str, account_name: str, rows: list[dict]) -> int:
    inserted = 0
    for r in rows:
        obj = BankLine(company_id=company_id, fy=fy, account_name=account_name, **r)
        db.add(obj)
        inserted += 1
    db.commit()
    return inserted

def list_bank_lines(db: Session, company_id: str, fy: str, account_name: str | None = None) -> list[BankLine]:
    q = db.query(BankLine).filter(BankLine.company_id == company_id, BankLine.fy == fy)
    if account_name:
        q = q.filter(BankLine.account_name == account_name)
    return q.order_by(BankLine.txn_date.asc()).all()

def clear_bank_lines(db: Session, company_id: str, fy: str, account_name: str | None = None) -> int:
    q = db.query(BankLine).filter(BankLine.company_id == company_id, BankLine.fy == fy)
    if account_name:
        q = q.filter(BankLine.account_name == account_name)
    count = q.count()
    q.delete(synchronize_session=False)
    db.commit()
    return count
