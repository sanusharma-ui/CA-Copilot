from pydantic import BaseModel, Field
from typing import Optional

class IngestResult(BaseModel):
    company_id: str
    fy: str
    inserted: int
    updated: int
    warnings: list[str] = []

class TrialBalanceIngestParams(BaseModel):
    company_id: str = Field(..., description="Company ID")
    fy: str = Field(..., description="Financial year label, e.g., '2024-25'")

class BankStatementIngestParams(BaseModel):
    company_id: str
    fy: str
    account_name: Optional[str] = None

class BookTransactionsIngestParams(BaseModel):
    company_id: str
    fy: str
    account_name: Optional[str] = None
