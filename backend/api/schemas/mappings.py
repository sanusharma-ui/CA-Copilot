from pydantic import BaseModel, Field
from typing import Optional

class MappingUpdateRequest(BaseModel):
    company_id: str
    ledger_name: str = Field(..., min_length=1)
    category: str = Field(..., min_length=1)
    account_type: str = Field(..., min_length=1)  # asset/liability/income/expense/equity/unknown
    confidence: Optional[float] = 1.0
    updated_by: str = "manual"
