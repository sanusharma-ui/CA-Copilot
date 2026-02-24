from __future__ import annotations
from sqlalchemy.orm import Session

from backend.engines.base import Engine, EngineResult
from backend.engines.context import EngineContext
from backend.data.models.bank_line import BankLine
from backend.data.models.transaction import BookTransaction
from backend.data.repositories.recon_repo import clear_recon_links, insert_recon_links
from backend.utils.dates import days_between, clamp_int
from backend.utils.text import similarity, token_overlap

class ReconEngine(Engine):
    name = "recon.bank_vs_books"

    def run(self, ctx: EngineContext, **kwargs) -> EngineResult:
        db: Session = ctx.db
        account_name = (kwargs.get("account_name") or "Bank").strip()
        max_days = int(kwargs.get("max_days") or 3)
        min_score = float(kwargs.get("min_score") or 0.60)
        max_days = clamp_int(max_days, 1, 10)

        bank_lines = (
            db.query(BankLine)
            .filter(BankLine.company_id == ctx.company_id, BankLine.fy == ctx.fy, BankLine.account_name == account_name)
            .order_by(BankLine.txn_date.asc())
            .all()
        )
        book_tx = (
            db.query(BookTransaction)
            .filter(BookTransaction.company_id == ctx.company_id, BookTransaction.fy == ctx.fy, BookTransaction.account_name == account_name)
            .order_by(BookTransaction.txn_date.asc())
            .all()
        )

        if not bank_lines:
            return EngineResult(ok=False, name=self.name, data={}, errors=["No bank statement lines found. Upload /ingest/bank-statement"])
        if not book_tx:
            return EngineResult(ok=False, name=self.name, data={}, errors=["No book transactions found. Upload /ingest/book-transactions"])

        # Clear previous matches
        cleared = clear_recon_links(db, ctx.company_id, ctx.fy)

        tx_used: set[str] = set()
        matches = []
        unmatched_bank = []
        unmatched_books = []

        # Pre-index tx by amount bucket (signed)
        def signed_bank(x: BankLine) -> float:
            return float(x.credit or 0.0) - float(x.debit or 0.0)

        def signed_tx(x: BookTransaction) -> float:
            amt = float(x.amount or 0.0)
            return amt if (x.direction or "").lower().startswith("cr") or (x.direction or "").lower() == "credit" else -amt

        # Use rounding to 2 decimals for indexing
        tx_by_amt: dict[float, list[BookTransaction]] = {}
        for t in book_tx:
            s = round(signed_tx(t), 2)
            tx_by_amt.setdefault(s, []).append(t)

        for b in bank_lines:
            b_amt = round(signed_bank(b), 2)

            candidates = tx_by_amt.get(b_amt, [])
            best = None
            best_score = 0.0

            for t in candidates:
                if t.id in tx_used:
                    continue

                dd = days_between(b.txn_date, t.txn_date)
                if dd > max_days:
                    continue

                date_score = 1.0 - (dd / max_days) if max_days else 1.0
                narr_sim = similarity(b.narration or "", t.narration or "")
                narr_tok = token_overlap(b.narration or "", t.narration or "")
                narr_score = (narr_sim + narr_tok) / 2.0

                # Amount already matched, so weight date + narration mostly
                score = (0.55 * date_score) + (0.45 * narr_score)

                if score > best_score:
                    best_score = score
                    best = t

            if best and best_score >= min_score:
                tx_used.add(best.id)
                matches.append({
                    "bank_line_id": b.id,
                    "transaction_id": best.id,
                    "match_score": round(best_score, 3),
                    "status": "matched",
                })
            else:
                unmatched_bank.append({
                    "id": b.id,
                    "date": b.txn_date.isoformat(),
                    "amount": b_amt,
                    "narration": (b.narration or "")[:160],
                })

        # Unmatched book tx
        for t in book_tx:
            if t.id not in tx_used:
                unmatched_books.append({
                    "id": t.id,
                    "date": t.txn_date.isoformat(),
                    "amount": round(signed_tx(t), 2),
                    "narration": (t.narration or "")[:160],
                    "ref": t.ref,
                })

        inserted = insert_recon_links(db, ctx.company_id, ctx.fy, matches)

        data = {
            "company_id": ctx.company_id,
            "fy": ctx.fy,
            "account_name": account_name,
            "cleared_previous": cleared,
            "matched": inserted,
            "unmatched_bank_count": len(unmatched_bank),
            "unmatched_books_count": len(unmatched_books),
            "unmatched_bank_sample": unmatched_bank[:20],
            "unmatched_books_sample": unmatched_books[:20],
            "params": {"max_days": max_days, "min_score": min_score},
        }
        warnings = []
        if len(unmatched_bank) > 0:
            warnings.append("Some bank lines are still unmatched. You may need better narration/date alignment or missing book entries.")
        return EngineResult(ok=True, name=self.name, data=data, warnings=warnings)
