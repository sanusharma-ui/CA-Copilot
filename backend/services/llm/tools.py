from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Tuple, Union

from sqlalchemy import text, inspect
from sqlalchemy.orm import Session

from backend.engines.context import EngineContext
from backend.engines.registry import get_engine, list_engines
from backend.data.repositories.run_repo import save_engine_run
from backend.utils.hashing import stable_hash

from backend.data.models.tb_row import TrialBalanceRow
from backend.data.models.bank_line import BankLine
from backend.data.models.transaction import BookTransaction
from backend.data.models.mapping import LedgerMapping
from backend.data.models.engine_run import EngineRun

# ------------------------
# Tool catalog
# ------------------------
TOOL_SPECS: List[Dict[str, Any]] = [
    {"name": "tools.list", "args_schema": {}, "description": "List all available tools with args schema."},
    {"name": "engines.list", "args_schema": {}, "description": "List all registered deterministic engines."},

    {"name": "workspace.status", "args_schema": {"company_id": "str", "fy": "str"}, "description": "Upload flags + row counts for TB/Bank/Books/Mappings for a company_id+fy."},

    # Reports
    {
        "name": "reports.get_latest",
        "args_schema": {"engine_name": "str", "company_id": "str", "fy": "str", "input_hash": "str?"},
        "description": "Fetch latest stored engine output. If input_hash is provided, returns only matching input_hash (prevents stale numbers).",
    },
    {
        "name": "reports.get_value",
        "args_schema": {"engine_name": "str", "company_id": "str", "fy": "str", "path": "str", "input_hash": "str?"},
        "description": "Fetch a specific value from a stored engine report using dotted path (e.g., 'kpis.current_ratio'). Optional input_hash prevents stale reads.",
    },

    # Engines
    {
        "name": "engine.run",
        "args_schema": {"engine_name": "str", "company_id": "str", "fy": "str", "params": "dict", "input_hash": "str?"},
        "description": "Run deterministic engine and store output. Optional input_hash stored with the run.",
    },

    # DB helpers
    {"name": "db.schema", "args_schema": {}, "description": "DB schema (read-only)."},
    {"name": "db.stats", "args_schema": {"company_id": "str", "fy": "str"}, "description": "Row counts for key tables (read-only)."},
    {"name": "db.sample", "args_schema": {"table": "str", "company_id": "str?", "fy": "str?", "limit": "int?<=50"}, "description": "Sample rows from allowed tables (read-only)."},
    {"name": "db.query", "args_schema": {"sql": "SELECT/WITH only", "limit": "int?<=200"}, "description": "Safe SELECT query (read-only)."},
]


# ------------------------
# SQL safety
# ------------------------
_BANNED = ["insert", "update", "delete", "drop", "alter", "create", "pragma", "attach", "detach", "vacuum", "replace"]


def _is_safe_select(sql: str) -> Tuple[bool, str]:
    s = (sql or "").strip().lower()
    if not s:
        return False, "Empty SQL"
    if s.endswith(";"):
        s = s[:-1].strip()
    if ";" in s:
        return False, "Multiple statements are not allowed"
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
    m = re.search(r"\blimit\s+(\d+)\b", s, re.IGNORECASE)
    if m:
        existing = int(m.group(1))
        if existing > limit:
            s = re.sub(r"\blimit\s+\d+\b", f"LIMIT {limit}", s, flags=re.IGNORECASE)
        return s
    return s + f" LIMIT {limit}"


def _make_input_hash(db: Session, company_id: str, fy: str) -> str:
    tb_count = db.query(TrialBalanceRow).filter(TrialBalanceRow.company_id == company_id, TrialBalanceRow.fy == fy).count()
    bank_count = db.query(BankLine).filter(BankLine.company_id == company_id, BankLine.fy == fy).count()
    tx_count = db.query(BookTransaction).filter(BookTransaction.company_id == company_id, BookTransaction.fy == fy).count()
    map_count = db.query(LedgerMapping).filter(LedgerMapping.company_id == company_id).count()
    return stable_hash({"tb": tb_count, "bank": bank_count, "tx": tx_count, "maps": map_count, "fy": fy})


# ------------------------
# Path getter (for reports.get_value)
# ------------------------
def _parse_path(path: str) -> List[Union[str, int]]:
    p = (path or "").strip()
    if not p:
        return []
    tokens: List[Union[str, int]] = []
    parts = p.split(".")
    for part in parts:
        if not part:
            continue
        m = re.match(r"^([^\[]+)", part)
        if m:
            tokens.append(m.group(1))
        for idx_m in re.finditer(r"\[(\d+)\]", part):
            tokens.append(int(idx_m.group(1)))
    return tokens


def _get_by_path(obj: Any, path: str) -> Any:
    tokens = _parse_path(path)
    cur = obj
    for tok in tokens:
        if isinstance(tok, int):
            if isinstance(cur, list) and 0 <= tok < len(cur):
                cur = cur[tok]
            else:
                return None
        else:
            if isinstance(cur, dict) and tok in cur:
                cur = cur[tok]
            else:
                return None
    return cur


# ------------------------
# Tool dispatcher
# ------------------------
def dispatch_tool(db: Session, tool_name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    tool = (tool_name or "").strip()

    if tool == "tools.list":
        return {"ok": True, "tools": TOOL_SPECS}

    if tool == "engines.list":
        return {"ok": True, "engines": list_engines()}

    if tool == "workspace.status":
        company_id = args.get("company_id")
        fy = args.get("fy")
        if not company_id or not fy:
            return {"ok": False, "error": "company_id and fy are required"}

        tb_count = db.query(TrialBalanceRow).filter(TrialBalanceRow.company_id == company_id, TrialBalanceRow.fy == fy).count()
        bank_count = db.query(BankLine).filter(BankLine.company_id == company_id, BankLine.fy == fy).count()
        tx_count = db.query(BookTransaction).filter(BookTransaction.company_id == company_id, BookTransaction.fy == fy).count()
        map_count = db.query(LedgerMapping).filter(LedgerMapping.company_id == company_id).count()

        flags = {
            "trial_balance_uploaded": tb_count > 0,
            "bank_uploaded": bank_count > 0,
            "books_uploaded": tx_count > 0,
            "has_mappings": map_count > 0,
            "recon_possible": (bank_count > 0 and tx_count > 0),
        }

        return {
            "ok": True,
            "company_id": company_id,
            "fy": fy,
            "counts": {"tb_rows": tb_count, "bank_lines": bank_count, "transactions": tx_count, "mappings": map_count},
            "flags": flags,
            "input_hash": _make_input_hash(db, company_id, fy),
        }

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
        limit = max(1, min(int(args.get("limit") or 10), 50))

        allowed = {"companies", "tb_rows", "bank_lines", "transactions", "mappings", "recon_links", "engine_runs"}
        if table not in allowed:
            return {"ok": False, "error": f"Unsupported table '{table}'. Allowed: {sorted(allowed)}"}

        where = []
        params = {}
        if company_id and table != "companies":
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
        limit = max(1, min(int(args.get("limit") or 50), 200))
        ok, reason = _is_safe_select(sql)
        if not ok:
            return {"ok": False, "error": f"Unsafe SQL: {reason}"}

        sql2 = _ensure_limit(sql, limit)
        try:
            rows = db.execute(text(sql2)).mappings().all()
            return {"ok": True, "sql": sql2, "rows": [dict(r) for r in rows]}
        except Exception as e:
            return {"ok": False, "error": f"SQL error: {e}"}

    # ---- Reports ----
    if tool == "reports.get_latest":
        engine_name = args.get("engine_name")
        company_id = args.get("company_id")
        fy = args.get("fy")
        input_hash = (args.get("input_hash") or "").strip() or None

        if not engine_name or not company_id or not fy:
            return {"ok": False, "error": "engine_name, company_id, fy are required"}

        q = (
            db.query(EngineRun)
            .filter(
                EngineRun.company_id == company_id,
                EngineRun.fy == fy,
                EngineRun.engine_name == engine_name,
            )
            .order_by(EngineRun.created_at.desc())
        )
        if input_hash:
            q = q.filter(EngineRun.input_hash == input_hash)

        run = q.first()
        if not run:
            return {"ok": False, "error": "No report found"}

        try:
            out = json.loads(run.output_json or "{}")
        except Exception:
            out = {"raw": run.output_json}

        return {
            "ok": True,
            "engine_name": engine_name,
            "company_id": company_id,
            "fy": fy,
            "created_at": run.created_at.isoformat(),
            "input_hash": run.input_hash,
            "output": out,
        }

    if tool == "reports.get_value":
        engine_name = args.get("engine_name")
        company_id = args.get("company_id")
        fy = args.get("fy")
        path = (args.get("path") or "").strip()
        input_hash = (args.get("input_hash") or "").strip() or None

        if not engine_name or not company_id or not fy or not path:
            return {"ok": False, "error": "engine_name, company_id, fy, path are required"}

        latest = dispatch_tool(db, "reports.get_latest", {
            "engine_name": engine_name,
            "company_id": company_id,
            "fy": fy,
            "input_hash": input_hash,
        })
        if not latest.get("ok"):
            return {"ok": False, "error": f"Report not available for engine={engine_name}. Run engine.run first."}

        out = latest.get("output") or {}
        value = _get_by_path(out, path)

        if value is None:
            return {"ok": False, "error": f"Path not found: {path}", "engine_name": engine_name, "path": path}

        return {
            "ok": True,
            "engine_name": engine_name,
            "company_id": company_id,
            "fy": fy,
            "input_hash": latest.get("input_hash"),
            "created_at": latest.get("created_at"),
            "path": path,
            "value": value,
            "value_type": type(value).__name__,
        }

    # ---- Engines ----
    if tool == "engine.run":
        engine_name = args.get("engine_name")
        company_id = args.get("company_id")
        fy = args.get("fy")
        params = args.get("params") or {}
        input_hash = (args.get("input_hash") or "").strip() or None

        if not engine_name or not company_id or not fy:
            return {"ok": False, "error": "engine_name, company_id, fy are required"}

        try:
            engine = get_engine(engine_name)
        except Exception:
            return {"ok": False, "error": f"Unknown engine: {engine_name}"}

        ctx = EngineContext(db=db, company_id=company_id, fy=fy)
        result = engine.run(ctx, **params)

        stored_hash = None
        if result.ok:
            stored_hash = input_hash or _make_input_hash(db, company_id, fy)
            out_json = json.dumps(result.data, ensure_ascii=False, default=str)
            save_engine_run(db, company_id, fy, engine_name, stored_hash, out_json)

        return {
            "ok": result.ok,
            "engine_name": engine_name,
            "company_id": company_id,
            "fy": fy,
            "input_hash": stored_hash,
            "data": result.data,
            "warnings": result.warnings,
            "errors": result.errors,
        }

    return {"ok": False, "error": f"Unknown tool: {tool_name}"}