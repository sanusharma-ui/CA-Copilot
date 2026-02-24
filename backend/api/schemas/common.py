from pydantic import BaseModel
from typing import Any, Optional

class APIResponse(BaseModel):
    ok: bool = True
    data: Any = None
    error: Optional[str] = None
