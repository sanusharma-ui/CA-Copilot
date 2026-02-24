from __future__ import annotations
import uuid
from datetime import datetime
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy import String, DateTime, Text, Index
from backend.data.db import Base

class EngineRun(Base):
    __tablename__ = "engine_runs"
    __table_args__ = (
        Index("ix_run_company_fy_engine", "company_id", "fy", "engine_name"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    company_id: Mapped[str] = mapped_column(String(36), nullable=False)
    fy: Mapped[str] = mapped_column(String(20), nullable=False)
    engine_name: Mapped[str] = mapped_column(String(80), nullable=False)

    input_hash: Mapped[str] = mapped_column(String(64), default="")
    output_json: Mapped[str] = mapped_column(Text, default="{}")

    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)
