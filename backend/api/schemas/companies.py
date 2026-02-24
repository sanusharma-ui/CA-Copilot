from pydantic import BaseModel, Field

class CompanyCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)

class CompanyResponse(BaseModel):
    id: str
    name: str
    created_at: str
