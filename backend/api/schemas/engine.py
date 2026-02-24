from pydantic import BaseModel, Field
from typing import Any, Dict, Optional

class EngineRunRequest(BaseModel):
    company_id: str
    fy: str
    engine_name: str = Field(..., description="e.g., 'normalization.run', 'financials.generate'")
    params: Dict[str, Any] = {}

class EngineRunResponse(BaseModel):
    ok: bool
    engine_name: str
    data: Dict[str, Any]
    warnings: list[str] = []
    errors: list[str] = []

class EnginesListResponse(BaseModel):
    engines: list[str]
