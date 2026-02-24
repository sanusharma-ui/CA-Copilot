from __future__ import annotations
from sqlalchemy.orm import Session
from backend.engines.base import Engine, EngineResult
from backend.engines.context import EngineContext
from backend.data.models.tb_row import TrialBalanceRow
from backend.utils.fy import prev_fy_label

def _net_dr(row: TrialBalanceRow) -> float:
    return float(row.closing_dr or 0.0) - float(row.closing_cr or 0.0)

class AnalyticsEngine(Engine):
    name = "analytics.kpis"

    def run(self, ctx: EngineContext, **kwargs) -> EngineResult:
        db: Session = ctx.db
        rows = (
            db.query(TrialBalanceRow)
            .filter(TrialBalanceRow.company_id == ctx.company_id, TrialBalanceRow.fy == ctx.fy)
            .all()
        )
        if not rows:
            return EngineResult(ok=False, name=self.name, data={}, errors=["No trial balance rows found"])

        # Totals
        income = 0.0
        expense = 0.0
        current_assets = 0.0
        current_liab = 0.0
        trade_receivables = 0.0
        trade_payables = 0.0
        purchases = 0.0

        for r in rows:
            net = _net_dr(r)
            acct = (r.account_type or "unknown").lower()
            cat = (r.category or "").lower()

            if acct == "income":
                income += max(-net, 0.0)
            elif acct == "expense":
                exp_amt = max(net, 0.0)
                expense += exp_amt
                if "cogs" in cat or "purchase" in cat:
                    purchases += exp_amt
            elif acct == "asset":
                a = max(net, 0.0)
                # crude current asset bucket
                if any(k in cat for k in ["cash", "bank", "trade receivables", "inventory"]):
                    current_assets += a
                if "trade receivables" in cat:
                    trade_receivables += a
            elif acct == "liability":
                l = max(-net, 0.0)
                if any(k in cat for k in ["trade payables", "gst payable", "tds payable"]):
                    current_liab += l
                if "trade payables" in cat:
                    trade_payables += l

        profit = income - expense

        kpis = {}
        kpis["total_income"] = round(income, 2)
        kpis["total_expense"] = round(expense, 2)
        kpis["profit"] = round(profit, 2)

        if income > 0:
            kpis["net_profit_margin_pct"] = round((profit / income) * 100.0, 2)
        else:
            kpis["net_profit_margin_pct"] = None

        if current_liab > 0:
            kpis["current_ratio"] = round(current_assets / current_liab, 3)
        else:
            kpis["current_ratio"] = None

        if income > 0:
            kpis["debtor_days_est"] = round((trade_receivables / income) * 365.0, 1)
        else:
            kpis["debtor_days_est"] = None

        if purchases > 0:
            kpis["creditor_days_est"] = round((trade_payables / purchases) * 365.0, 1)
        else:
            kpis["creditor_days_est"] = None

        notes = []
        if current_assets == 0 and current_liab == 0:
            notes.append("Current ratio could not be estimated. Ensure mapping for current assets/liabilities (Cash/Bank/Debtors/Creditors/GST/TDS).")
        if purchases == 0:
            notes.append("Creditor days estimation needs purchases/COGS classification.")
        if trade_receivables == 0:
            notes.append("Debtor days estimation needs Trade Receivables classification.")

        # YoY comparison if previous FY exists
        prev = prev_fy_label(ctx.fy)
        yoy = None
        if prev:
            prev_rows = (
                db.query(TrialBalanceRow)
                .filter(TrialBalanceRow.company_id == ctx.company_id, TrialBalanceRow.fy == prev)
                .all()
            )
            if prev_rows:
                prev_income = sum(max(-_net_dr(r), 0.0) for r in prev_rows if (r.account_type or "").lower() == "income")
                prev_expense = sum(max(_net_dr(r), 0.0) for r in prev_rows if (r.account_type or "").lower() == "expense")
                prev_profit = prev_income - prev_expense

                yoy = {
                    "prev_fy": prev,
                    "income_change_pct": round(((income - prev_income) / prev_income) * 100.0, 2) if prev_income else None,
                    "expense_change_pct": round(((expense - prev_expense) / prev_expense) * 100.0, 2) if prev_expense else None,
                    "profit_change_pct": round(((profit - prev_profit) / abs(prev_profit)) * 100.0, 2) if prev_profit else None,
                    "prev_totals": {"income": round(prev_income, 2), "expense": round(prev_expense, 2), "profit": round(prev_profit, 2)},
                }

        data = {
            "company_id": ctx.company_id,
            "fy": ctx.fy,
            "kpis": kpis,
            "notes": notes,
            "yoy": yoy,
        }
        return EngineResult(ok=True, name=self.name, data=data, warnings=[])
