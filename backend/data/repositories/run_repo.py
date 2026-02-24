from __future__ import annotations
from sqlalchemy.orm import Session
from sqlalchemy import desc
from backend.data.models.engine_run import EngineRun

def save_engine_run(db: Session, company_id: str, fy: str, engine_name: str, input_hash: str, output_json: str) -> EngineRun:
    run = EngineRun(company_id=company_id, fy=fy, engine_name=engine_name, input_hash=input_hash, output_json=output_json)
    db.add(run)
    db.commit()
    db.refresh(run)
    return run

def latest_engine_run(db: Session, company_id: str, fy: str, engine_name: str) -> EngineRun | None:
    return (
        db.query(EngineRun)
        .filter(EngineRun.company_id == company_id, EngineRun.fy == fy, EngineRun.engine_name == engine_name)
        .order_by(desc(EngineRun.created_at))
        .first()
    )
