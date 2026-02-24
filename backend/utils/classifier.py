from __future__ import annotations
from dataclasses import dataclass
from typing import Tuple

@dataclass
class MappingGuess:
    category: str
    account_type: str
    confidence: float

def guess_mapping(ledger_name: str) -> MappingGuess:
    name = (ledger_name or "").lower().strip()

    # Quick keyword rules
    # Assets
    if any(k in name for k in ["cash", "petty cash"]):
        return MappingGuess(category="Cash", account_type="asset", confidence=0.95)
    if any(k in name for k in ["bank", "hdfc", "icici", "sbi", "axis", "kotak"]):
        return MappingGuess(category="Bank", account_type="asset", confidence=0.85)
    if any(k in name for k in ["debtors", "sundry debtors", "receivable", "accounts receivable"]):
        return MappingGuess(category="Trade Receivables", account_type="asset", confidence=0.9)
    if any(k in name for k in ["creditors", "sundry creditors", "payable", "accounts payable"]):
        return MappingGuess(category="Trade Payables", account_type="liability", confidence=0.9)
    if any(k in name for k in ["stock", "inventory"]):
        return MappingGuess(category="Inventory", account_type="asset", confidence=0.8)
    if any(k in name for k in ["fixed asset", "plant", "machinery", "equipment", "furniture", "computer", "laptop"]):
        return MappingGuess(category="Fixed Assets", account_type="asset", confidence=0.75)

    # Liabilities
    if any(k in name for k in ["loan", "secured loan", "unsecured loan", "od", "overdraft"]):
        return MappingGuess(category="Loans", account_type="liability", confidence=0.85)
    if any(k in name for k in ["gst payable", "output gst", "gst liability"]):
        return MappingGuess(category="GST Payable", account_type="liability", confidence=0.8)
    if any(k in name for k in ["tds payable", "t.d.s payable"]):
        return MappingGuess(category="TDS Payable", account_type="liability", confidence=0.8)

    # Equity
    if any(k in name for k in ["capital", "partner capital", "share capital", "reserves", "retained earnings"]):
        return MappingGuess(category="Capital & Reserves", account_type="equity", confidence=0.8)

    # Income
    if any(k in name for k in ["sales", "revenue", "turnover", "income", "service income", "consulting"]):
        return MappingGuess(category="Revenue", account_type="income", confidence=0.8)

    # Expense
    expense_keywords = [
        "rent", "salary", "wages", "electricity", "power", "telephone", "internet",
        "travelling", "travel", "conveyance", "fuel", "repair", "repairs",
        "advertising", "marketing", "commission", "stationery", "printing",
        "professional fees", "legal", "consultancy", "audit fees",
        "bank charges", "interest", "office expense", "misc", "general expense"
    ]
    if any(k in name for k in expense_keywords):
        return MappingGuess(category="Operating Expenses", account_type="expense", confidence=0.7)

    # COGS/Purchases
    if any(k in name for k in ["purchase", "cogs", "cost of goods", "direct expense", "direct expenses"]):
        return MappingGuess(category="COGS / Purchases", account_type="expense", confidence=0.75)

    # Suspense / unknown
    if any(k in name for k in ["suspense", "round off", "rounding", "misc", "miscellaneous"]):
        return MappingGuess(category="Suspense / Misc", account_type="unknown", confidence=0.6)

    return MappingGuess(category="Unmapped", account_type="unknown", confidence=0.3)
