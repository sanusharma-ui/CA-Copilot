from __future__ import annotations
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

@dataclass
class EngineResult:
    ok: bool
    name: str
    data: Dict[str, Any]
    warnings: List[str] = None
    errors: List[str] = None

    def __post_init__(self):
        if self.warnings is None:
            self.warnings = []
        if self.errors is None:
            self.errors = []

class Engine:
    name: str = "base"

    def run(self, ctx: "EngineContext", **kwargs) -> EngineResult:
        raise NotImplementedError
