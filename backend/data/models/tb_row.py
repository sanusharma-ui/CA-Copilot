from __future__ import annotations
import uuid
from datetime import datetime
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy import String, Float, DateTime, Index, UniqueConstraint
from backend.data.db import Base

class TrialBalanceRow(Base):
    __tablename__ = "tb_rows"
    __table_args__ = (
        UniqueConstraint("company_id", "fy", "ledger_name", name="uq_tb_company_fy_ledger"),
        Index("ix_tb_company_fy", "company_id", "fy"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    company_id: Mapped[str] = mapped_column(String(36), nullable=False)
    fy: Mapped[str] = mapped_column(String(20), nullable=False)

    ledger_name: Mapped[str] = mapped_column(String(200), nullable=False)

    opening_dr: Mapped[float] = mapped_column(Float, default=0.0)
    opening_cr: Mapped[float] = mapped_column(Float, default=0.0)
    debit: Mapped[float] = mapped_column(Float, default=0.0)
    credit: Mapped[float] = mapped_column(Float, default=0.0)
    closing_dr: Mapped[float] = mapped_column(Float, default=0.0)
    closing_cr: Mapped[float] = mapped_column(Float, default=0.0)

    # classification (populated by normalization engine)
    account_type: Mapped[str] = mapped_column(String(20), default="unknown")  # asset/liability/income/expense/equity/unknown
    category: Mapped[str] = mapped_column(String(120), default="Unmapped")

    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)
