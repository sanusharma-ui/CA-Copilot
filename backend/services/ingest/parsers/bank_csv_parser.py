from __future__ import annotations
import csv
import io
from datetime import datetime, date
from typing import Any

def _clean_num(x: Any) -> float:
    if x is None:
        return 0.0
    s = str(x).strip().replace(",", "")
    if not s:
        return 0.0
    try:
        return float(s)
    except Exception:
        return 0.0

def _parse_date(x: Any) -> date:
    s = str(x or "").strip()
    if not s:
        return datetime.utcnow().date()
    # try common formats
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%m/%d/%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except Exception:
            pass
    # fallback: today
    return datetime.utcnow().date()

def parse_bank_statement_csv(content: bytes) -> list[dict]:
    '''
    Flexible bank CSV parser.
    Expected columns (any case):
      - date
      - narration/description/particulars
      - debit/withdrawal
      - credit/deposit
      - amount (optional)
      - balance (optional)
    '''
    text = content.decode("utf-8", errors="ignore")
    f = io.StringIO(text)
    reader = csv.DictReader(f)
    rows = []
    headers = [h or "" for h in (reader.fieldnames or [])]
    lower_map = {h.lower().strip(): h for h in headers}

    def pick(*names: str) -> str | None:
        for n in names:
            if n.lower() in lower_map:
                return lower_map[n.lower()]
        return None

    col_date = pick("date", "txn date", "transaction date", "value date")
    col_narr = pick("narration", "description", "particulars", "details", "remarks")
    col_debit = pick("debit", "withdrawal", "dr", "debits")
    col_credit = pick("credit", "deposit", "cr", "credits")
    col_amount = pick("amount", "amt")
    col_balance = pick("balance", "bal")

    for r in reader:
        txn_date = _parse_date(r.get(col_date)) if col_date else datetime.utcnow().date()
        narration = (r.get(col_narr) or "").strip() if col_narr else ""
        debit = _clean_num(r.get(col_debit)) if col_debit else 0.0
        credit = _clean_num(r.get(col_credit)) if col_credit else 0.0
        amount = _clean_num(r.get(col_amount)) if col_amount else 0.0
        balance = _clean_num(r.get(col_balance)) if col_balance else 0.0

        # If amount is present but debit/credit not, attempt to infer:
        if amount and (debit == 0.0 and credit == 0.0):
            # default: amount as debit if narration implies withdrawal; else credit
            hint = narration.lower()
            if any(k in hint for k in ["dr", "debit", "withdraw", "wdl", "atm", "upi"]):
                debit = amount
            else:
                credit = amount

        rows.append({
            "txn_date": txn_date,
            "narration": narration,
            "debit": debit,
            "credit": credit,
            "amount": amount or (debit if debit else credit),
            "balance": balance
        })
    return rows
