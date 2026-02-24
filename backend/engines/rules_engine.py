from __future__ import annotations
from sqlalchemy.orm import Session

from backend.engines.base import Engine, EngineResult
from backend.engines.context import EngineContext
from backend.data.models.tb_row import TrialBalanceRow
from backend.data.models.mapping import LedgerMapping
from backend.data.models.transaction import BookTransaction
from backend.data.models.recon_link import ReconLink
from backend.data.models.bank_line import BankLine

def _net_dr(closing_dr: float, closing_cr: float) -> float:
    return float(closing_dr or 0.0) - float(closing_cr or 0.0)

class RulesEngine(Engine):
    name = "rules.checks"

    def run(self, ctx: EngineContext, **kwargs) -> EngineResult:
        db: Session = ctx.db
        high_value_threshold = float(kwargs.get("high_value_threshold") or 100000.0)
        round_threshold_digits = int(kwargs.get("round_threshold_digits") or 3)  # 3 => 1000 multiples

        flags = []
        warnings = []

        tb = (
            db.query(TrialBalanceRow)
            .filter(TrialBalanceRow.company_id == ctx.company_id, TrialBalanceRow.fy == ctx.fy)
            .all()
        )
        if not tb:
            return EngineResult(ok=False, name=self.name, data={}, errors=["No trial balance rows found"])

        # TB balance
        total_dr = sum(float(r.closing_dr or 0.0) for r in tb)
        total_cr = sum(float(r.closing_cr or 0.0) for r in tb)
        diff = abs(total_dr - total_cr)
        if diff > 1.0:
            flags.append({
                "severity": "high" if diff > 1000 else "medium",
                "title": "Trial balance not matching",
                "description": f"Closing totals mismatch: DR={total_dr:.2f}, CR={total_cr:.2f}, Diff={diff:.2f}.",
                "evidence": {"closing_dr": total_dr, "closing_cr": total_cr, "diff": diff}
            })

        # Negative / unusual balances
        for r in tb:
            net = _net_dr(r.closing_dr, r.closing_cr)
            acct = (r.account_type or "unknown").lower()
            if acct == "asset" and net < -0.01:
                flags.append({
                    "severity": "medium",
                    "title": "Asset has credit balance",
                    "description": f"Asset ledger '{r.ledger_name}' shows credit balance (net DR {net:.2f}).",
                    "evidence": {"ledger": r.ledger_name, "net_dr": net, "category": r.category}
                })
            if acct == "liability" and net > 0.01:
                flags.append({
                    "severity": "medium",
                    "title": "Liability has debit balance",
                    "description": f"Liability ledger '{r.ledger_name}' shows debit balance (net DR {net:.2f}).",
                    "evidence": {"ledger": r.ledger_name, "net_dr": net, "category": r.category}
                })
            if acct == "income" and net > 0.01:
                flags.append({
                    "severity": "low",
                    "title": "Income ledger shows debit balance",
                    "description": f"Income ledger '{r.ledger_name}' shows debit balance (net DR {net:.2f}). Check reversals/credit notes.",
                    "evidence": {"ledger": r.ledger_name, "net_dr": net, "category": r.category}
                })

        # Suspense / misc ledgers
        suspense = [r for r in tb if (r.category or "").lower().find("suspense") >= 0 or (r.ledger_name or "").lower().find("suspense") >= 0]
        if suspense:
            flags.append({
                "severity": "high",
                "title": "Suspense / Misc balances present",
                "description": f"{len(suspense)} ledgers look like Suspense/Misc. These should be reviewed before finalization.",
                "evidence": {"ledgers": [{"ledger": x.ledger_name, "net_dr": _net_dr(x.closing_dr, x.closing_cr)} for x in suspense[:20]]}
            })

        # Low confidence mappings
        low_maps = (
            db.query(LedgerMapping)
            .filter(LedgerMapping.company_id == ctx.company_id, LedgerMapping.confidence < 0.6)
            .all()
        )
        if low_maps:
            flags.append({
                "severity": "medium",
                "title": "Low-confidence ledger mappings",
                "description": f"{len(low_maps)} ledgers were auto-mapped with low confidence. Review for accuracy.",
                "evidence": {"sample": [{"ledger": m.ledger_name, "category": m.category, "account_type": m.account_type, "confidence": m.confidence} for m in low_maps[:20]]}
            })

        # Transactions-based checks (if available)
        tx = (
            db.query(BookTransaction)
            .filter(BookTransaction.company_id == ctx.company_id, BookTransaction.fy == ctx.fy)
            .all()
        )
        if tx:
            big = [t for t in tx if float(t.amount or 0.0) >= high_value_threshold]
            if big:
                flags.append({
                    "severity": "medium",
                    "title": "High-value bank book transactions",
                    "description": f"{len(big)} transactions are >= {high_value_threshold:.0f}. Check supporting documents/approvals.",
                    "evidence": {"sample": [{"date": t.txn_date.isoformat(), "amount": t.amount, "dir": t.direction, "narr": (t.narration or '')[:120]} for t in big[:20]]}
                })

            # Round figure detection
            def is_round(amount: float) -> bool:
                base = 10 ** round_threshold_digits
                return base > 0 and (int(round(amount)) % base == 0)

            round_tx = [t for t in tx if is_round(float(t.amount or 0.0)) and float(t.amount or 0.0) > 0]
            if round_tx:
                flags.append({
                    "severity": "low",
                    "title": "Round-figure transactions",
                    "description": f"{len(round_tx)} transactions are round figures (multiple of 10^{round_threshold_digits}). Review if any look unusual.",
                    "evidence": {"sample": [{"date": t.txn_date.isoformat(), "amount": t.amount, "dir": t.direction, "narr": (t.narration or '')[:120]} for t in round_tx[:20]]}
                })

            empty_narr = [t for t in tx if not (t.narration or "").strip()]
            if empty_narr:
                flags.append({
                    "severity": "low",
                    "title": "Missing narration in book transactions",
                    "description": f"{len(empty_narr)} book transactions have empty narration. Add narration for audit trail.",
                    "evidence": {"sample": [{"date": t.txn_date.isoformat(), "amount": t.amount, "dir": t.direction, "ref": t.ref} for t in empty_narr[:20]]}
                })
        else:
            warnings.append("No book transactions found. Rules based on transactions are skipped.")

        # Recon-based checks
        recon = db.query(ReconLink).filter(ReconLink.company_id == ctx.company_id, ReconLink.fy == ctx.fy).count()
        bank_lines = db.query(BankLine).filter(BankLine.company_id == ctx.company_id, BankLine.fy == ctx.fy).count()
        if bank_lines > 0 and recon == 0:
            flags.append({
                "severity": "medium",
                "title": "Bank reconciliation not done",
                "description": "Bank statement lines are present but no reconciliation results found. Run recon.bank_vs_books engine.",
                "evidence": {"bank_lines": bank_lines, "recon_links": recon}
            })

        data = {
            "company_id": ctx.company_id,
            "fy": ctx.fy,
            "flags_count": len(flags),
            "flags": flags[:200],
        }
        return EngineResult(ok=True, name=self.name, data=data, warnings=warnings)
