from __future__ import annotations
import csv
import io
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

def parse_trial_balance_csv(content: bytes) -> list[dict]:
    '''
    Accepts a CSV export of Trial Balance.
    We try to be flexible with column names.

    Expected (any case):
      - ledger / particulars / name
      - opening dr, opening cr
      - debit, credit
      - closing dr, closing cr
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

    col_ledger = pick("ledger", "particulars", "name", "ledger name", "account", "accounts")
    col_open_dr = pick("opening dr", "op dr", "opening debit", "opening_debit")
    col_open_cr = pick("opening cr", "op cr", "opening credit", "opening_credit")
    col_debit = pick("debit", "dr", "total debit", "debits")
    col_credit = pick("credit", "cr", "total credit", "credits")
    col_close_dr = pick("closing dr", "cl dr", "closing debit", "closing_debit")
    col_close_cr = pick("closing cr", "cl cr", "closing credit", "closing_credit")

    for r in reader:
        ledger = (r.get(col_ledger) or "").strip() if col_ledger else ""
        if not ledger:
            # skip blank lines
            continue
        row = {
            "ledger_name": ledger,
            "opening_dr": _clean_num(r.get(col_open_dr)) if col_open_dr else 0.0,
            "opening_cr": _clean_num(r.get(col_open_cr)) if col_open_cr else 0.0,
            "debit": _clean_num(r.get(col_debit)) if col_debit else 0.0,
            "credit": _clean_num(r.get(col_credit)) if col_credit else 0.0,
            "closing_dr": _clean_num(r.get(col_close_dr)) if col_close_dr else 0.0,
            "closing_cr": _clean_num(r.get(col_close_cr)) if col_close_cr else 0.0,
        }
        rows.append(row)
    return rows
