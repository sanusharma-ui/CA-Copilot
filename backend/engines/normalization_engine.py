from __future__ import annotations
from sqlalchemy.orm import Session

from backend.engines.base import Engine, EngineResult
from backend.engines.context import EngineContext
from backend.data.models.tb_row import TrialBalanceRow
from backend.data.repositories.mapping_repo import get_mapping, upsert_mapping
from backend.utils.classifier import guess_mapping

class NormalizationEngine(Engine):
    name = "normalization.run"

    def run(self, ctx: EngineContext, **kwargs) -> EngineResult:
        db: Session = ctx.db
        rows = (
            db.query(TrialBalanceRow)
            .filter(TrialBalanceRow.company_id == ctx.company_id, TrialBalanceRow.fy == ctx.fy)
            .all()
        )
        if not rows:
            return EngineResult(ok=False, name=self.name, data={}, errors=["No trial balance rows found for company+fy"])

        updated = 0
        created_maps = 0
        low_conf = 0

        for r in rows:
            m = get_mapping(db, ctx.company_id, r.ledger_name)
            if m:
                r.category = m.category
                r.account_type = m.account_type
                updated += 1
                continue

            guess = guess_mapping(r.ledger_name)
            upsert_mapping(
                db,
                ctx.company_id,
                r.ledger_name,
                category=guess.category,
                account_type=guess.account_type,
                confidence=guess.confidence,
                updated_by="engine",
            )
            r.category = guess.category
            r.account_type = guess.account_type
            created_maps += 1
            if guess.confidence < 0.6:
                low_conf += 1

        db.commit()

        warnings = []
        if low_conf:
            warnings.append(f"{low_conf} ledgers were mapped with low confidence (<0.60). Review mappings if needed.")

        # Basic TB balance check
        total_dr = sum(float(x.closing_dr or 0.0) for x in rows)
        total_cr = sum(float(x.closing_cr or 0.0) for x in rows)
        diff = abs(total_dr - total_cr)
        if diff > 1.0:
            warnings.append(f"Trial balance is not perfectly balanced. DR={total_dr:.2f}, CR={total_cr:.2f}, Diff={diff:.2f}")

        data = {
            "company_id": ctx.company_id,
            "fy": ctx.fy,
            "tb_rows": len(rows),
            "mappings_created": created_maps,
            "rows_updated": updated,
            "totals": {"closing_dr": round(total_dr, 2), "closing_cr": round(total_cr, 2), "diff": round(diff, 2)},
        }
        return EngineResult(ok=True, name=self.name, data=data, warnings=warnings)
