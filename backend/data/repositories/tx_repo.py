from __future__ import annotations
from sqlalchemy.orm import Session
from backend.data.models.transaction import BookTransaction

def insert_transactions(db: Session, company_id: str, fy: str, account_name: str, rows: list[dict]) -> int:
    inserted = 0
    for r in rows:
        obj = BookTransaction(company_id=company_id, fy=fy, account_name=account_name, **r)
        db.add(obj)
        inserted += 1
    db.commit()
    return inserted

def list_transactions(db: Session, company_id: str, fy: str, account_name: str | None = None) -> list[BookTransaction]:
    q = db.query(BookTransaction).filter(BookTransaction.company_id == company_id, BookTransaction.fy == fy)
    if account_name:
        q = q.filter(BookTransaction.account_name == account_name)
    return q.order_by(BookTransaction.txn_date.asc()).all()

def clear_transactions(db: Session, company_id: str, fy: str, account_name: str | None = None) -> int:
    q = db.query(BookTransaction).filter(BookTransaction.company_id == company_id, BookTransaction.fy == fy)
    if account_name:
        q = q.filter(BookTransaction.account_name == account_name)
    count = q.count()
    q.delete(synchronize_session=False)
    db.commit()
    return count
