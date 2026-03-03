from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Any, List, Optional, Tuple
from collections import defaultdict
from sqlalchemy.orm import Session

from backend.engines.base import Engine, EngineResult
from backend.engines.context import EngineContext
from backend.data.models.tb_row import TrialBalanceRow
from backend.utils.fy import prev_fy_label


# -------------------------
# Helpers
# -------------------------

def _net_dr(row: TrialBalanceRow) -> float:
    # +ve => net debit, -ve => net credit
    return float(row.closing_dr or 0.0) - float(row.closing_cr or 0.0)

def _safe_div(n: float, d: float) -> Optional[float]:
    if d is None or abs(d) < 1e-12:
        return None
    return n / d

def _round(x: Optional[float], nd: int = 2) -> Optional[float]:
    return None if x is None else round(float(x), nd)

def _lower(x: Optional[str]) -> str:
    return (x or "").strip().lower()

def _has_any(text: str, keys: List[str]) -> bool:
    t = text.lower()
    return any(k in t for k in keys)

def _clamp0(x: float) -> float:
    return x if x > 0 else 0.0


# -------------------------
# Classification
# -------------------------

@dataclass
class LedgerClass:
    group: str               # e.g. "sales", "cogs", "opex", "cash_bank", "receivables", "inventory", "input_gst", ...
    confidence: float
    why: str

class CAClassifier:
    """
    Deterministic classifier using:
    - account_type (income/expense/asset/liability/equity)
    - category (your mapping)
    - ledger_name (fallback)
    This is intentionally strict + transparent.
    """

    # keyword dictionaries (you can tune)
    SALES_KEYS = ["sales", "revenue", "turnover", "service income", "fees"]
    OTHER_INCOME_KEYS = ["interest", "commission", "discount received", "misc income", "other income"]
    COGS_KEYS = ["cogs", "cost of goods", "purchase", "purchases", "direct expense", "opening stock", "closing stock"]
    INVENTORY_KEYS = ["inventory", "stock", "closing stock", "opening stock"]
    CASH_BANK_KEYS = ["cash", "bank", "hdfc", "icici", "sbi", "axis", "kotak"]
    RECEIVABLE_KEYS = ["trade receivable", "sundry debtor", "debtors", "accounts receivable", "customer"]
    PAYABLE_KEYS = ["trade payable", "sundry creditor", "creditors", "accounts payable", "supplier"]
    INPUT_GST_KEYS = ["input gst", "gst input", "itc", "input tax credit"]
    OUTPUT_GST_KEYS = ["output gst", "gst payable", "gst output"]
    TDS_KEYS = ["tds payable", "tds", "t.d.s"]
    LOAN_KEYS = ["loan", "borrow", "od", "overdraft", "cc limit", "cash credit"]
    EQUITY_KEYS = ["capital", "partner", "share capital", "reserves", "retained earnings", "drawing"]

    def classify(self, r: TrialBalanceRow) -> LedgerClass:
        acct = _lower(r.account_type)
        cat = _lower(r.category)
        name = _lower(r.ledger_name)

        text = f"{cat} {name}"

        # Income split
        if acct == "income":
            if _has_any(text, self.SALES_KEYS):
                return LedgerClass("sales", 0.95, "income + sales keywords")
            if _has_any(text, self.OTHER_INCOME_KEYS):
                return LedgerClass("other_income", 0.85, "income + other income keywords")
            return LedgerClass("income_other", 0.70, "income default")

        # Expense split
        if acct == "expense":
            if _has_any(text, self.COGS_KEYS):
                return LedgerClass("cogs", 0.90, "expense + cogs/purchase keywords")
            return LedgerClass("opex", 0.75, "expense default (opex)")

        # Asset split
        if acct == "asset":
            if _has_any(text, self.CASH_BANK_KEYS):
                return LedgerClass("cash_bank", 0.90, "asset + cash/bank keywords")
            if _has_any(text, self.RECEIVABLE_KEYS) or "trade receivables" in cat:
                return LedgerClass("receivables", 0.90, "asset + receivable keywords")
            if _has_any(text, self.INVENTORY_KEYS):
                return LedgerClass("inventory", 0.85, "asset + inventory keywords")
            if _has_any(text, self.INPUT_GST_KEYS):
                return LedgerClass("input_gst", 0.85, "asset + input GST keywords")
            return LedgerClass("asset_other", 0.60, "asset default")

        # Liability split
        if acct == "liability":
            if _has_any(text, self.PAYABLE_KEYS) or "trade payables" in cat:
                return LedgerClass("payables", 0.90, "liability + payable keywords")
            if _has_any(text, self.OUTPUT_GST_KEYS) or "gst payable" in cat:
                return LedgerClass("gst_payable", 0.85, "liability + GST payable keywords")
            if _has_any(text, self.TDS_KEYS) or "tds payable" in cat:
                return LedgerClass("tds_payable", 0.85, "liability + TDS keywords")
            if _has_any(text, self.LOAN_KEYS):
                return LedgerClass("borrowings", 0.80, "liability + loan keywords")
            return LedgerClass("liability_other", 0.60, "liability default")

        if acct == "equity":
            if _has_any(text, self.EQUITY_KEYS):
                return LedgerClass("equity", 0.85, "equity + keywords")
            return LedgerClass("equity_other", 0.70, "equity default")

        return LedgerClass("unmapped", 0.30, "unknown account_type")


# -------------------------
# Engine
# -------------------------

class CABeastEngine(Engine):
    """
    One engine to compute a full CA-style analytical pack from Trial Balance.
    LLM should NOT recompute anything; it only reads this output and writes narrative/actions.
    """
    name = "ca.beast_pack"

    def run(self, ctx: EngineContext, **kwargs) -> EngineResult:
        db: Session = ctx.db
        rows = (
            db.query(TrialBalanceRow)
            .filter(TrialBalanceRow.company_id == ctx.company_id, TrialBalanceRow.fy == ctx.fy)
            .all()
        )
        if not rows:
            return EngineResult(ok=False, name=self.name, data={}, errors=["No trial balance rows found"])

        clf = CAClassifier()

        # Buckets
        sums = defaultdict(float)
        details = defaultdict(list)

        mapping_quality = {"unmapped": 0, "low_conf_like": 0, "total": len(rows)}
        flags: List[Dict[str, Any]] = []
        warnings: List[str] = []

        # Totals (for TB sanity)
        total_dr = sum(float(r.closing_dr or 0.0) for r in rows)
        total_cr = sum(float(r.closing_cr or 0.0) for r in rows)
        tb_diff = round(abs(total_dr - total_cr), 2)

        if tb_diff > 1.0:
            flags.append({
                "severity": "high" if tb_diff > 1000 else "medium",
                "title": "Trial balance mismatch",
                "description": f"TB closing totals mismatch. DR={total_dr:.2f}, CR={total_cr:.2f}, Diff={tb_diff:.2f}",
                "evidence": {"closing_dr": total_dr, "closing_cr": total_cr, "diff": tb_diff}
            })

        # Loop classify
        for r in rows:
            net = _net_dr(r)
            acct = _lower(r.account_type)
            cat = _lower(r.category)
            name = (r.ledger_name or "").strip()

            c = clf.classify(r)

            # balance normalization
            # income => credit balances (net is negative); expense/assets => debit (net positive)
            if acct == "income":
                amt = _clamp0(-net)
            elif acct in ("expense", "asset"):
                amt = _clamp0(net)
            elif acct in ("liability", "equity"):
                amt = _clamp0(-net)
            else:
                amt = 0.0

            sums[c.group] += amt
            if amt != 0.0:
                details[c.group].append({
                    "ledger": name,
                    "category": r.category,
                    "account_type": r.account_type,
                    "amount": round(amt, 2),
                    "why": c.why,
                    "confidence": c.confidence,
                })

            # mapping-quality / anomalies
            if _lower(r.category) in ("", "unmapped", "unknown"):
                mapping_quality["unmapped"] += 1

            # unusual sign checks
            if acct == "asset" and net < -0.01:
                flags.append({
                    "severity": "medium",
                    "title": "Asset has credit balance",
                    "description": f"Asset ledger '{name}' shows credit balance (net DR {net:.2f})",
                    "evidence": {"ledger": name, "net_dr": round(net, 2), "category": r.category}
                })
            if acct == "liability" and net > 0.01:
                flags.append({
                    "severity": "medium",
                    "title": "Liability has debit balance",
                    "description": f"Liability ledger '{name}' shows debit balance (net DR {net:.2f})",
                    "evidence": {"ledger": name, "net_dr": round(net, 2), "category": r.category}
                })

        # -------------------------
        # Core computed values
        # -------------------------
        sales = sums["sales"]  # strict "sales" bucket
        total_income = sums["sales"] + sums["other_income"] + sums["income_other"]

        cogs = sums["cogs"]
        opex = sums["opex"]
        total_expense = cogs + opex

        gross_profit = sales - cogs
        ebit = gross_profit - opex   # proxy (no dep/interest separation unless mapped)
        net_profit = total_income - total_expense

        # Balance sheet working buckets
        cash_bank = sums["cash_bank"]
        receivables = sums["receivables"]
        inventory = sums["inventory"]
        input_gst = sums["input_gst"]

        payables = sums["payables"]
        gst_payable = sums["gst_payable"]
        tds_payable = sums["tds_payable"]
        other_cl = sums["liability_other"]  # may include current or long-term; treat as "other liab"

        borrowings = sums["borrowings"]

        current_assets = cash_bank + receivables + inventory + input_gst + sums["asset_other"]
        current_liabilities = payables + gst_payable + tds_payable + other_cl

        # Working capital
        working_capital = current_assets - current_liabilities
        # Quick assets = current assets minus inventory (common CA metric)
        quick_assets = current_assets - inventory

        # Days
        debtor_days = None
        if sales > 0 and receivables >= 0:
            debtor_days = (receivables / sales) * 365.0

        creditor_days = None
        # creditor days should ideally use purchases/COGS; we use cogs as proxy
        if cogs > 0 and payables >= 0:
            creditor_days = (payables / cogs) * 365.0

        inventory_days = None
        if cogs > 0 and inventory >= 0:
            inventory_days = (inventory / cogs) * 365.0

        ccc = None
        if debtor_days is not None and creditor_days is not None and inventory_days is not None:
            ccc = debtor_days + inventory_days - creditor_days

        # Ratios
        current_ratio = _safe_div(current_assets, current_liabilities)
        quick_ratio = _safe_div(quick_assets, current_liabilities)
        cash_ratio = _safe_div(cash_bank, current_liabilities)

        gross_margin = _safe_div(gross_profit, sales)
        net_margin = _safe_div(net_profit, total_income)

        # Leverage-ish proxies
        debt_to_income = _safe_div(borrowings, total_income)
        payables_to_sales = _safe_div(payables, sales)

        # -------------------------
        # Quality notes & flags
        # -------------------------
        notes: List[str] = []

        if sales <= 0:
            notes.append("Sales bucket is 0. Ensure revenue ledgers are mapped to Sales/Revenue for debtor-days and margins.")
        if cogs <= 0:
            notes.append("COGS/Purchases bucket is 0. Creditor-days / inventory-days will be unreliable until purchases/COGS mapping is correct.")
        if receivables == 0:
            notes.append("Receivables bucket is 0. Debtor-days will be 0/None unless debtors are mapped as Trade Receivables.")
        if payables == 0:
            notes.append("Payables bucket is 0. Creditor-days will be 0/None unless creditors are mapped as Trade Payables.")
        if mapping_quality["unmapped"] > 0:
            notes.append(f"{mapping_quality['unmapped']} ledgers look unmapped/unknown. KPI accuracy depends on correct mapping.")

        # Simple cash-flow proxy: if cash is high but profit low, or profit high but cash low, warn
        if net_profit > 0 and cash_bank <= 0:
            flags.append({
                "severity": "medium",
                "title": "Profit but low cash/bank",
                "description": "Net profit is positive but cash/bank bucket is low. Check collections/working capital lock-up.",
                "evidence": {"net_profit": round(net_profit, 2), "cash_bank": round(cash_bank, 2)}
            })

        # Suggest not paying creditors faster if creditor days already higher
        if debtor_days is not None and creditor_days is not None:
            if creditor_days > debtor_days:
                notes.append("Creditor days > Debtor days: working capital cycle is supportive (suppliers funding). Avoid 'pay creditors faster' unless discounts/relationship needs.")

        # -------------------------
        # YoY (optional)
        # -------------------------
        yoy = None
        prev = prev_fy_label(ctx.fy)
        if prev:
            prev_rows = (
                db.query(TrialBalanceRow)
                .filter(TrialBalanceRow.company_id == ctx.company_id, TrialBalanceRow.fy == prev)
                .all()
            )
            if prev_rows:
                prev_sums = defaultdict(float)
                for r in prev_rows:
                    net = _net_dr(r)
                    acct = _lower(r.account_type)
                    c = clf.classify(r)
                    if acct == "income":
                        amt = _clamp0(-net)
                    elif acct in ("expense", "asset"):
                        amt = _clamp0(net)
                    elif acct in ("liability", "equity"):
                        amt = _clamp0(-net)
                    else:
                        amt = 0.0
                    prev_sums[c.group] += amt

                prev_sales = prev_sums["sales"]
                prev_income = prev_sums["sales"] + prev_sums["other_income"] + prev_sums["income_other"]
                prev_cogs = prev_sums["cogs"]
                prev_opex = prev_sums["opex"]
                prev_profit = prev_income - (prev_cogs + prev_opex)

                yoy = {
                    "prev_fy": prev,
                    "sales_change_pct": _round(_safe_div((sales - prev_sales), prev_sales) * 100.0 if prev_sales else None, 2),
                    "income_change_pct": _round(_safe_div((total_income - prev_income), prev_income) * 100.0 if prev_income else None, 2),
                    "profit_change_pct": _round(_safe_div((net_profit - prev_profit), abs(prev_profit)) * 100.0 if prev_profit else None, 2),
                    "prev_totals": {
                        "sales": round(prev_sales, 2),
                        "income": round(prev_income, 2),
                        "profit": round(prev_profit, 2),
                    }
                }

        # -------------------------
        # Output pack (LLM-ready)
        # -------------------------
        kpis = {
            # P&L
            "sales": round(sales, 2),
            "total_income": round(total_income, 2),
            "cogs": round(cogs, 2),
            "opex": round(opex, 2),
            "total_expense": round(total_expense, 2),
            "gross_profit": round(gross_profit, 2),
            "ebit_proxy": round(ebit, 2),
            "net_profit": round(net_profit, 2),
            "gross_margin_pct": _round(gross_margin * 100.0 if gross_margin is not None else None, 2),
            "net_margin_pct": _round(net_margin * 100.0 if net_margin is not None else None, 2),

            # Balance-sheet (working buckets)
            "cash_bank": round(cash_bank, 2),
            "receivables": round(receivables, 2),
            "inventory": round(inventory, 2),
            "input_gst": round(input_gst, 2),
            "current_assets": round(current_assets, 2),
            "payables": round(payables, 2),
            "gst_payable": round(gst_payable, 2),
            "tds_payable": round(tds_payable, 2),
            "borrowings": round(borrowings, 2),
            "current_liabilities": round(current_liabilities, 2),
            "working_capital": round(working_capital, 2),

            # Ratios
            "current_ratio": _round(current_ratio, 3),
            "quick_ratio": _round(quick_ratio, 3),
            "cash_ratio": _round(cash_ratio, 3),
            "debt_to_income": _round(debt_to_income, 3),
            "payables_to_sales": _round(payables_to_sales, 3),

            # Days / cycle
            "debtor_days": _round(debtor_days, 1),
            "creditor_days": _round(creditor_days, 1),
            "inventory_days": _round(inventory_days, 1),
            "cash_conversion_cycle_days": _round(ccc, 1),

            # TB quality
            "tb_diff": tb_diff,
            "mapping_unmapped_count": mapping_quality["unmapped"],
        }

        # Evidence breakdown (top ledgers per bucket)
        # Keep it compact for UI/LLM; you can increase limits later
        breakdown = {}
        for g, arr in details.items():
            arr_sorted = sorted(arr, key=lambda x: x["amount"], reverse=True)
            breakdown[g] = arr_sorted[:20]

        data = {
            "company_id": ctx.company_id,
            "fy": ctx.fy,
            "engine": self.name,
            "kpis": kpis,
            "notes": notes,
            "flags": flags[:200],
            "yoy": yoy,
            "breakdown_top_ledgers": breakdown,
            "meta": {
                "classifier_version": "v1",
                "definitions": {
                    "debtor_days": "(Trade Receivables / Sales) * 365",
                    "creditor_days": "(Trade Payables / COGS) * 365 (COGS used as purchases proxy)",
                    "current_ratio": "Current Assets / Current Liabilities",
                    "quick_ratio": "(Current Assets - Inventory) / Current Liabilities",
                    "ccc": "Debtor Days + Inventory Days - Creditor Days",
                }
            }
        }
        return EngineResult(ok=True, name=self.name, data=data, warnings=warnings)