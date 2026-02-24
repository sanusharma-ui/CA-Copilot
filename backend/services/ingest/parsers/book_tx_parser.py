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
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%m/%d/%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except Exception:
            pass
    return datetime.utcnow().date()

def parse_book_transactions_csv(content: bytes) -> list[dict]:
    '''
    Parser for "books-side" bank transactions export.
    Expected columns:
      - date
      - narration/description
      - debit OR credit OR amount + direction
      - ref (optional)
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

    col_date = pick("date", "txn date", "transaction date", "voucher date")
    col_narr = pick("narration", "description", "particulars", "details", "remarks")
    col_debit = pick("debit", "dr")
    col_credit = pick("credit", "cr")
    col_amount = pick("amount", "amt")
    col_dir = pick("direction", "type", "dr/cr")
    col_ref = pick("ref", "reference", "voucher no", "voucher", "cheque no", "chq no")

    for r in reader:
        txn_date = _parse_date(r.get(col_date)) if col_date else datetime.utcnow().date()
        narration = (r.get(col_narr) or "").strip() if col_narr else ""
        debit = _clean_num(r.get(col_debit)) if col_debit else 0.0
        credit = _clean_num(r.get(col_credit)) if col_credit else 0.0
        amount = _clean_num(r.get(col_amount)) if col_amount else 0.0
        direction = (r.get(col_dir) or "").strip().lower() if col_dir else ""

        if debit and not credit:
            direction = "debit"
            amount = debit
        elif credit and not debit:
            direction = "credit"
            amount = credit
        else:
            if direction in ("dr", "debit"):
                direction = "debit"
            elif direction in ("cr", "credit"):
                direction = "credit"
            else:
                # infer if possible
                if amount and any(k in narration.lower() for k in ["credit", "cr", "deposit", "received"]):
                    direction = "credit"
                else:
                    direction = "debit" if amount else "debit"

        ref = (r.get(col_ref) or "").strip() if col_ref else ""

        rows.append({
            "txn_date": txn_date,
            "narration": narration,
            "direction": direction,
            "amount": amount,
            "ref": ref
        })
    return rows
