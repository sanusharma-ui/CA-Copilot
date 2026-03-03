from __future__ import annotations
from typing import Dict, List
from .base import Engine

_REGISTRY: Dict[str, Engine] = {}

def register(engine: Engine) -> None:
    _REGISTRY[engine.name] = engine

def get_engine(name: str) -> Engine:
    if name not in _REGISTRY:
        raise KeyError(f"Unknown engine: {name}")
    return _REGISTRY[name]

def list_engines() -> List[str]:
    return sorted(_REGISTRY.keys())

def register_all() -> None:
    # Import engines and register them
    from .normalization_engine import NormalizationEngine
    from .recon_engine import ReconEngine
    from .financials_engine import FinancialsEngine
    from .rules_engine import RulesEngine
    from .analytics_engine import AnalyticsEngine
    from .ca_beast_engine import CABeastEngine  # ✅ NEW

    register(NormalizationEngine())
    register(ReconEngine())
    register(FinancialsEngine())
    register(RulesEngine())
    register(AnalyticsEngine())
    register(CABeastEngine())  