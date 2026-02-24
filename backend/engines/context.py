from __future__ import annotations
from dataclasses import dataclass
from sqlalchemy.orm import Session

@dataclass
class EngineContext:
    db: Session
    company_id: str
    fy: str
