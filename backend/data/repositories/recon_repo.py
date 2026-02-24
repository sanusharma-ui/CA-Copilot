from __future__ import annotations
from sqlalchemy.orm import Session
from backend.data.models.recon_link import ReconLink

def clear_recon_links(db: Session, company_id: str, fy: str) -> int:
    q = db.query(ReconLink).filter(ReconLink.company_id == company_id, ReconLink.fy == fy)
    count = q.count()
    q.delete(synchronize_session=False)
    db.commit()
    return count

def insert_recon_links(db: Session, company_id: str, fy: str, rows: list[dict]) -> int:
    inserted = 0
    for r in rows:
        obj = ReconLink(company_id=company_id, fy=fy, **r)
        db.add(obj)
        inserted += 1
    db.commit()
    return inserted

def list_recon_links(db: Session, company_id: str, fy: str) -> list[ReconLink]:
    return db.query(ReconLink).filter(ReconLink.company_id == company_id, ReconLink.fy == fy).all()
