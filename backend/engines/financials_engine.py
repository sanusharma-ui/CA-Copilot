from __future__ import annotations
from collections import defaultdict
from sqlalchemy.orm import Session

from backend.engines.base import Engine, EngineResult
from backend.engines.context import EngineContext
from backend.data.models.tb_row import TrialBalanceRow

def _net_dr(row: TrialBalanceRow) -> float:
    return float(row.closing_dr or 0.0) - float(row.closing_cr or 0.0)

class FinancialsEngine(Engine):
    name = "financials.generate"

    def run(self, ctx: EngineContext, **kwargs) -> EngineResult:
        db: Session = ctx.db
        rows = (
            db.query(TrialBalanceRow)
            .filter(TrialBalanceRow.company_id == ctx.company_id, TrialBalanceRow.fy == ctx.fy)
            .all()
        )
        if not rows:
            return EngineResult(ok=False, name=self.name, data={}, errors=["No trial balance rows found. Upload TB and run normalization first."])

        income_by_cat = defaultdict(float)
        expense_by_cat = defaultdict(float)
        assets_by_cat = defaultdict(float)
        liab_by_cat = defaultdict(float)
        equity_by_cat = defaultdict(float)

        warnings = []
        unmapped = []

        for r in rows:
            net = _net_dr(r)
            acct = (r.account_type or "unknown").lower()
            cat = (r.category or "Unmapped").strip() or "Unmapped"

            if acct == "income":
                amt = max(-net, 0.0)
                if amt == 0.0 and abs(net) > 0.01:
                    warnings.append(f"Income ledger has debit balance (check): {r.ledger_name}")
                income_by_cat[cat] += amt
            elif acct == "expense":
                amt = max(net, 0.0)
                if amt == 0.0 and abs(net) > 0.01:
                    warnings.append(f"Expense ledger has credit balance (check): {r.ledger_name}")
                expense_by_cat[cat] += amt
            elif acct == "asset":
                amt = max(net, 0.0)
                if amt == 0.0 and abs(net) > 0.01:
                    warnings.append(f"Asset ledger has credit balance (check): {r.ledger_name}")
                assets_by_cat[cat] += amt
            elif acct == "liability":
                amt = max(-net, 0.0)
                if amt == 0.0 and abs(net) > 0.01:
                    warnings.append(f"Liability ledger has debit balance (check): {r.ledger_name}")
                liab_by_cat[cat] += amt
            elif acct == "equity":
                amt = max(-net, 0.0)
                equity_by_cat[cat] += amt
            else:
                unmapped.append({
                    "ledger": r.ledger_name,
                    "category": cat,
                    "account_type": acct,
                    "net_dr": round(net, 2),
                })

        total_income = sum(income_by_cat.values())
        total_expense = sum(expense_by_cat.values())
        profit = total_income - total_expense

        total_assets = sum(assets_by_cat.values())
        total_liab = sum(liab_by_cat.values())
        total_equity = sum(equity_by_cat.values())
        bs_diff = total_assets - (total_liab + total_equity + profit)

        # Sort helper
        def sort_dict(d):
            return dict(sorted(d.items(), key=lambda kv: kv[1], reverse=True))

        data = {
            "company_id": ctx.company_id,
            "fy": ctx.fy,
            "pnl": {
                "income_by_category": sort_dict({k: round(v, 2) for k, v in income_by_cat.items() if v}),
                "expense_by_category": sort_dict({k: round(v, 2) for k, v in expense_by_cat.items() if v}),
                "totals": {
                    "total_income": round(total_income, 2),
                    "total_expense": round(total_expense, 2),
                    "profit": round(profit, 2),
                },
            },
            "balance_sheet": {
                "assets_by_category": sort_dict({k: round(v, 2) for k, v in assets_by_cat.items() if v}),
                "liabilities_by_category": sort_dict({k: round(v, 2) for k, v in liab_by_cat.items() if v}),
                "equity_by_category": sort_dict({k: round(v, 2) for k, v in equity_by_cat.items() if v}),
                "totals": {
                    "total_assets": round(total_assets, 2),
                    "total_liabilities": round(total_liab, 2),
                    "total_equity": round(total_equity, 2),
                },
                "balance_difference_note": "Difference is Assets - (Liabilities + Equity + Profit). Ideally close to 0 if mapping is perfect.",
                "difference": round(bs_diff, 2),
            },
            "unmapped_ledgers": unmapped[:200],
        }

        if abs(bs_diff) > 50.0:
            warnings.append("Balance sheet difference is high. Check mapping of income/expense vs equity and unmapped ledgers.")

        return EngineResult(ok=True, name=self.name, data=data, warnings=warnings)
