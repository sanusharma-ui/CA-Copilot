from pydantic import BaseModel, Field
from typing import Optional, Any, Dict

class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    company_id: str = Field(..., min_length=1)
    fy: str = Field(..., min_length=1)
    # optional image path for your existing code style; frontend can ignore for now
    image_path: Optional[str] = None
    # optional: if you want LLM to answer in a specific language
    language: Optional[str] = None

class ChatResponse(BaseModel):
    ok: bool
    answer: str
    debug: Optional[Dict[str, Any]] = None
