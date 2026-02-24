from pydantic import BaseModel
from typing import Any, Optional

class LatestReportRequest(BaseModel):
    company_id: str
    fy: str
    engine_name: str

class ReportResponse(BaseModel):
    ok: bool
    engine_name: str
    created_at: Optional[str] = None
    output: Any = None
