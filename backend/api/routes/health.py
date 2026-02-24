from fastapi import APIRouter
from backend.api.schemas.common import APIResponse

router = APIRouter()

@router.get("/health", response_model=APIResponse)
def health():
    return APIResponse(ok=True, data={"status": "ok"})
