from sqlalchemy.orm import Session
from backend.data.models.company import Company

def create_company(db: Session, name: str) -> Company:
    c = Company(name=name)
    db.add(c)
    db.commit()
    db.refresh(c)
    return c

def list_companies(db: Session) -> list[Company]:
    return db.query(Company).order_by(Company.created_at.desc()).all()

def get_company(db: Session, company_id: str) -> Company | None:
    return db.query(Company).filter(Company.id == company_id).first()
