from __future__ import annotations
import json
import re
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import text, inspect
from sqlalchemy.orm import Session

from backend.engines.context import EngineContext
from backend.engines.registry import get_engine
from backend.data.repositories.run_repo import latest_engine_run, save_engine_run
from backend.utils.hashing import stable_hash

from backend.data.models.tb_row import TrialBalanceRow
from backend.data.models.bank_line import BankLine
from backend.data.models.transaction import BookTransaction
from backend.data.models.mapping import LedgerMapping

# ------------------------
# SQL safety
# ------------------------
_BANNED = [
    "insert", "update", "delete", "drop", "alter", "create", "pragma",
    "attach", "detach", "vacuum", "replace"
]

def _is_safe_select(sql: str) -> Tuple[bool, str]:
    s = (sql or "").strip().lower()
    if not s:
        return False, "Empty SQL"

    # remove trailing semicolon
    if s.endswith(";"):
        s = s[:-1].strip()

    # forbid multiple statements
    if ";" in s:
        return False, "Multiple statements are not allowed"

    # forbid comments
    if "--" in s or "/*" in s or "*/" in s:
        return False, "SQL comments are not allowed"

    if not (s.startswith("select") or s.startswith("with")):
        return False, "Only SELECT queries are allowed"

    for k in _BANNED:
        if re.search(rf"\b{k}\b", s):
            return False, f"Banned keyword: {k}"

    return True, ""

def _ensure_limit(sql: str, limit: int) -> str:
    s = sql.strip()
    # If query already has LIMIT, keep it but cap it
    m = re.search(r"\blimit\s+(\d+)\b", s, re.IGNORECASE)
    if m:
        existing = int(m.group(1))
        if existing > limit:
            s = re.sub(r"\blimit\s+\d+\b", f"LIMIT {limit}", s, flags=re.IGNORECASE)
        return s
    return s + f" LIMIT {limit}"

# ------------------------
# Helpers
# ------------------------
def _make_input_hash(db: Session, company_id: str, fy: str) -> str:
    tb_count = db.query(TrialBalanceRow).filter(TrialBalanceRow.company_id == company_id, TrialBalanceRow.fy == fy).count()
    bank_count = db.query(BankLine).filter(BankLine.company_id == company_id, BankLine.fy == fy).count()
    tx_count = db.query(BookTransaction).filter(BookTransaction.company_id == company_id, BookTransaction.fy == fy).count()
    map_count = db.query(LedgerMapping).filter(LedgerMapping.company_id == company_id).count()
    return stable_hash({"tb": tb_count, "bank": bank_count, "tx": tx_count, "maps": map_count, "fy": fy})

# ------------------------
# Tool dispatcher
# ------------------------
def dispatch_tool(db: Session, tool_name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    tool = (tool_name or "").strip()

    if tool == "db.schema":
        insp = inspect(db.bind)
        tables = {}
        for t in insp.get_table_names():
            cols = insp.get_columns(t)
            tables[t] = [c["name"] + ":" + str(c["type"]) for c in cols]
        return {"ok": True, "tables": tables}

    if tool == "db.stats":
        company_id = args.get("company_id")
        fy = args.get("fy")
        if not company_id or not fy:
            return {"ok": False, "error": "company_id and fy are required"}
        return {
            "ok": True,
            "company_id": company_id,
            "fy": fy,
            "counts": {
                "tb_rows": db.query(TrialBalanceRow).filter(TrialBalanceRow.company_id == company_id, TrialBalanceRow.fy == fy).count(),
                "bank_lines": db.query(BankLine).filter(BankLine.company_id == company_id, BankLine.fy == fy).count(),
                "transactions": db.query(BookTransaction).filter(BookTransaction.company_id == company_id, BookTransaction.fy == fy).count(),
                "mappings": db.query(LedgerMapping).filter(LedgerMapping.company_id == company_id).count(),
            }
        }

    if tool == "db.sample":
        table = (args.get("table") or "").strip()
        company_id = args.get("company_id")
        fy = args.get("fy")
        limit = int(args.get("limit") or 10)
        limit = max(1, min(limit, 50))

        allowed = {"companies", "tb_rows", "bank_lines", "transactions", "mappings", "recon_links", "engine_runs"}
        if table not in allowed:
            return {"ok": False, "error": f"Unsupported table '{table}'. Allowed: {sorted(allowed)}"}

        # Build safe query
        where = []
        params = {}
        if company_id and table not in {"companies"}:
            where.append("company_id = :company_id")
            params["company_id"] = company_id
        if fy and table in {"tb_rows", "bank_lines", "transactions", "recon_links", "engine_runs"}:
            where.append("fy = :fy")
            params["fy"] = fy

        sql = f"SELECT * FROM {table}"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY 1 DESC"
        sql = _ensure_limit(sql, limit)

        rows = db.execute(text(sql), params).mappings().all()
        return {"ok": True, "table": table, "rows": [dict(r) for r in rows]}

    if tool == "db.query":
        sql = args.get("sql") or ""
        limit = int(args.get("limit") or 50)
        limit = max(1, min(limit, 200))

        ok, reason = _is_safe_select(sql)
        if not ok:
            return {"ok": False, "error": f"Unsafe SQL: {reason}"}

        sql2 = _ensure_limit(sql, limit)
        try:
            rows = db.execute(text(sql2)).mappings().all()
            return {"ok": True, "sql": sql2, "rows": [dict(r) for r in rows]}
        except Exception as e:
            return {"ok": False, "error": f"SQL error: {e}"}

    if tool == "reports.get_latest":
        engine_name = args.get("engine_name")
        company_id = args.get("company_id")
        fy = args.get("fy")
        if not engine_name or not company_id or not fy:
            return {"ok": False, "error": "engine_name, company_id, fy are required"}
        run = latest_engine_run(db, company_id, fy, engine_name)
        if not run:
            return {"ok": False, "error": "No report found"}
        try:
            out = json.loads(run.output_json or "{}")
        except Exception:
            out = {"raw": run.output_json}
        return {"ok": True, "engine_name": engine_name, "created_at": run.created_at.isoformat(), "output": out}

    if tool == "engine.run":
        engine_name = args.get("engine_name")
        company_id = args.get("company_id")
        fy = args.get("fy")
        params = args.get("params") or {}
        if not engine_name or not company_id or not fy:
            return {"ok": False, "error": "engine_name, company_id, fy are required"}

        try:
            engine = get_engine(engine_name)
        except Exception:
            return {"ok": False, "error": f"Unknown engine: {engine_name}"}

        ctx = EngineContext(db=db, company_id=company_id, fy=fy)
        result = engine.run(ctx, **params)

        if result.ok:
            input_hash = _make_input_hash(db, company_id, fy)
            out_json = json.dumps(result.data, ensure_ascii=False, default=str)
            save_engine_run(db, company_id, fy, engine_name, input_hash, out_json)

        return {
            "ok": result.ok,
            "engine_name": engine_name,
            "data": result.data,
            "warnings": result.warnings,
            "errors": result.errors,
        }

    return {"ok": False, "error": f"Unknown tool: {tool_name}"}
