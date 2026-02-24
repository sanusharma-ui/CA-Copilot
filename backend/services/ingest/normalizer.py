from __future__ import annotations
from typing import Any, List, Dict

def normalize_tb_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for r in rows:
        opening_dr = float(r.get("opening_dr") or 0.0)
        opening_cr = float(r.get("opening_cr") or 0.0)
        debit = float(r.get("debit") or 0.0)
        credit = float(r.get("credit") or 0.0)

        closing_dr = float(r.get("closing_dr") or 0.0)
        closing_cr = float(r.get("closing_cr") or 0.0)

        # If closing not provided, compute net closing:
        if closing_dr == 0.0 and closing_cr == 0.0:
            net = (opening_dr - opening_cr) + (debit - credit)
            if net >= 0:
                closing_dr = net
                closing_cr = 0.0
            else:
                closing_dr = 0.0
                closing_cr = abs(net)

        out.append({
            "ledger_name": (r.get("ledger_name") or "").strip(),
            "opening_dr": opening_dr,
            "opening_cr": opening_cr,
            "debit": debit,
            "credit": credit,
            "closing_dr": closing_dr,
            "closing_cr": closing_cr,
        })
    return out
