from __future__ import annotations
import uuid
from datetime import datetime, date
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy import String, Float, Date, DateTime, Index
from backend.data.db import Base

class BookTransaction(Base):
    __tablename__ = "transactions"
    __table_args__ = (
        Index("ix_tx_company_fy", "company_id", "fy"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    company_id: Mapped[str] = mapped_column(String(36), nullable=False)
    fy: Mapped[str] = mapped_column(String(20), nullable=False)
    account_name: Mapped[str] = mapped_column(String(120), default="Bank")

    txn_date: Mapped[date] = mapped_column(Date, nullable=False)
    narration: Mapped[str] = mapped_column(String(500), default="")
    direction: Mapped[str] = mapped_column(String(10), default="debit")  # debit/credit
    amount: Mapped[float] = mapped_column(Float, default=0.0)  # positive

    ref: Mapped[str] = mapped_column(String(120), default="")

    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)
