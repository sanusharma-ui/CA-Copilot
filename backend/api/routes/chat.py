from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from backend.data.db import get_db
from backend.api.deps import get_user_id, get_user_ip
from backend.api.schemas.common import APIResponse
from backend.api.schemas.chat import ChatRequest
from backend.services.llm.orchestrator import chat_with_tools

router = APIRouter()

@router.post("", response_model=APIResponse)
def chat(
    req: ChatRequest,
    db: Session = Depends(get_db),
    user_id: str = Depends(get_user_id),
    user_ip: str = Depends(get_user_ip),
):
    try:
        answer, dbg = chat_with_tools(
            db=db,
            user_message=req.message,
            company_id=req.company_id,
            fy=req.fy,
            user_id=user_id,
            user_ip=user_ip,
            image_path=req.image_path,
            language=req.language,
            debug=True,  # turn off later in prod
        )
        return APIResponse(ok=True, data={"answer": answer, "debug": dbg})
    except Exception as e:
        # Keep frontend stable even if LLM fails.
        return APIResponse(
            ok=False,
            error=str(e),
            data={
                "answer": "⚠️ Chat temporarily unavailable (LLM error). You can still use Uploads/Engines/Reports.",
                "debug": {"exception": str(e)},
            },
        )
