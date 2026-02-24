from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
import json

from backend.data.db import get_db
from backend.data.repositories.company_repo import get_company
from backend.data.repositories.run_repo import latest_engine_run
from backend.api.schemas.common import APIResponse

router = APIRouter()

@router.get("/latest", response_model=APIResponse)
def latest(
    company_id: str = Query(...),
    fy: str = Query(...),
    engine_name: str = Query(...),
    db: Session = Depends(get_db),
):
    company = get_company(db, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Company not found")

    run = latest_engine_run(db, company_id, fy, engine_name)
    if not run:
        return APIResponse(ok=False, error="No report found", data={"company_id": company_id, "fy": fy, "engine_name": engine_name})

    try:
        out = json.loads(run.output_json or "{}")
    except Exception:
        out = {"raw": run.output_json}

    return APIResponse(ok=True, data={
        "company_id": company_id,
        "fy": fy,
        "engine_name": engine_name,
        "created_at": run.created_at.isoformat(),
        "output": out,
    })
