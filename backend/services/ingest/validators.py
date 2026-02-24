from __future__ import annotations
from typing import Tuple, List

def validate_trial_balance(rows: list[dict]) -> Tuple[bool, List[str]]:
    warnings: List[str] = []
    if not rows:
        return False, ["Empty trial balance file"]

    total_dr = sum(float(r.get("closing_dr") or 0.0) for r in rows)
    total_cr = sum(float(r.get("closing_cr") or 0.0) for r in rows)

    # Allow small rounding difference
    diff = abs(total_dr - total_cr)
    if diff > 1.0:
        warnings.append(f"Trial balance closing totals not matching. DR={total_dr:.2f}, CR={total_cr:.2f}, Diff={diff:.2f}")

    return True, warnings
