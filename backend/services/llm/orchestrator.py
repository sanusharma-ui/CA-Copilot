from __future__ import annotations

import json
import logging
import math
import re
from typing import Any, Dict, Optional, Tuple, List, Iterable

from sqlalchemy.orm import Session

from backend.services.llm.prompts import SYSTEM_PROMPT_TOOLS
from backend.services.llm.responder import build_messages, call_llm
from backend.services.llm.tools import dispatch_tool
from backend.services.memory.store import load_memory, save_memory
from backend.services.memory.cache import make_cache_key, get_cached_response, set_cached_response
from backend.services.memory.ratelimit import is_user_rate_limited

from backend.services.safety.safety_engine import (
    detect_mood,
    fast_harm_check,
    detect_harm_category,
    detect_suicide_emergency,
    detect_dependency,
    contains_jailbreak_or_ooc,
    is_abusive,
    polish_reply,
    DEFLECTION_RESPONSE,
    CRISIS_RESPONSES,
)

logger = logging.getLogger(__name__)

# ---------------------------
# Small talk + preference heuristics (deterministic)
# ---------------------------
GENERAL_PATTERNS = [
    r"^hi\b", r"^hello\b", r"^hey\b", r"^hii\b", r"^heyy\b",
    r"^gm\b", r"^gn\b", r"^good morning\b", r"^good afternoon\b", r"^good evening\b", r"^good night\b",
    r"^\s*thanks?\b", r"^\s*thank you\b", r"^\s*thx\b", r"^\s*ty\b",
    r"^\s*ok\b", r"^\s*acha\b", r"^\s*cool\b",
]

LANG_PREF_PATTERNS = [
    (r"\bhinglish\b", "hinglish"),
    (r"\bhindi\b", "hindi"),
    (r"\benglish\b", "english"),
]

# ---------------------------
# Intent heuristics (deterministic)
# ---------------------------
FINANCE_HINTS = [
    # english
    "profit", "p&l", "pnl", "loss", "revenue", "sales", "turnover", "income", "expense", "expenses",
    "balance sheet", "balance-sheet", "bs", "assets", "liabilities", "equity", "cash flow", "cashflow",
    "working capital", "margin", "ratio", "kpi", "analysis", "insight", "recommend", "recommendation",
    "guidance", "advice", "strategy", "optimize", "increase", "reduce",

    # india-specific
    "gst", "tds", "itr", "gstr", "input tax", "output tax", "itc", "tax audit", "audit",
    "reconcile", "reconciliation", "bank mismatch", "unreconciled", "bank vs books",

    # hinglish/hindi
    "munafa", "nuksan", "bikri", "sales", "kharcha", "kharch", "aamdani", "aay", "vyay",
    "kitna", "kitni", "dikhao", "batao", "report", "numbers", "figures",
]

RECON_HINTS = [
    "recon", "reconcile", "reconciliation", "bank mismatch", "unreconciled", "unmatched",
    "bank vs books", "bank statement", "books transactions", "missing entries", "difference",
    "match", "matched", "unmatched", "mapping", "mapped",
    "reconcil",  # stem
]

RULES_HINTS = [
    "red flag", "red flags", "flags", "risk", "risks", "anomaly", "anomalies", "unusual", "suspicious",
    "rules", "checks", "compliance",
]

KPI_HINTS = [
    "kpi", "kpis", "ratio", "ratios", "trend", "trends", "benchmark", "compare", "comparison",
    "month", "monthly", "quarter", "qoq", "yoy", "year on year",
]

OPERATIONS_HINTS = [
    "upload", "import", "csv", "trial balance", "tb", "bank file", "books file",
    "workspace", "company", "financial year", "fy", "setup",
]

# NOTE: server-side gating to prevent "hello" => full reports.
GUIDE_HINTS = [
    "guide", "help", "improve", "increase", "reduce", "optimize", "strategy", "advice",
    "profit", "margin", "loss", "revenue", "sales", "income", "expense", "expenses",
    "balance sheet", "assets", "liabilities", "cash flow", "cashflow", "working capital",
    "gst", "tds", "tax", "kpi", "ratio", "reconcile", "reconciliation", "bank mismatch",
    "red flag", "unmapped", "mapping", "insight", "analysis",
]


def _clean_text(s: str) -> str:
    return (s or "").strip()


def _detect_language_request(text: str) -> Optional[str]:
    t = _clean_text(text).lower()
    for rx, lang in LANG_PREF_PATTERNS:
        if re.search(rx, t):
            return lang
    return None


def _is_small_talk(text: str) -> bool:
    t = _clean_text(text).lower()
    if not t:
        return True
    if len(t) <= 50 and any(re.search(rx, t) for rx in GENERAL_PATTERNS):
        return True
    return False


def _should_attach_reports(user_message: str) -> bool:
    """
    Attach engine outputs only when user is asking business/finance/help.
    Prevents "hello" => full P&L dump.
    """
    t = _clean_text(user_message).lower()
    if _is_small_talk(t):
        return False
    return any(h in t for h in GUIDE_HINTS)


def _detect_intent(user_message: str) -> str:
    """
    Deterministic intent classification. Output is stable and safe:
    - small_talk
    - ops
    - recon
    - rules
    - kpi
    - finance
    - general
    """
    t = _clean_text(user_message).lower()
    if _is_small_talk(t):
        return "small_talk"

    if any(h in t for h in OPERATIONS_HINTS):
        return "ops"

    if any(h in t for h in RECON_HINTS):
        return "recon"

    if any(h in t for h in RULES_HINTS):
        return "rules"

    if any(h in t for h in KPI_HINTS):
        return "kpi"

    if any(h in t for h in FINANCE_HINTS):
        return "finance"

    return "general"


# ---------------------------
# JSON parsing helpers
# ---------------------------
def _iter_json_objects(s: str) -> List[str]:
    """
    Legacy parser: extracts all JSON objects from the model output string.
    With JSON mode enabled, the model should return a single clean JSON object,
    but we keep this as a defensive fallback.
    """
    if not s:
        return []
    txt = s.strip().replace("```json", "").replace("```", "").strip()

    objs: List[str] = []
    depth = 0
    start = None
    in_str = False
    esc = False

    for i, ch in enumerate(txt):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue

        if ch == '"':
            in_str = True
            continue

        if ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}":
            if depth > 0:
                depth -= 1
                if depth == 0 and start is not None:
                    objs.append(txt[start:i + 1])
                    start = None

    return objs


def _parse_model_json(raw: str) -> Optional[Dict[str, Any]]:
    """
    Primary parse: json.loads on full output (works great with Groq JSON mode).
    Fallback: extract last plausible protocol JSON object.
    """
    if not raw:
        return None
    raw2 = raw.strip()
    if not raw2:
        return None

    try:
        obj = json.loads(raw2)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass

    candidates = _iter_json_objects(raw2)
    for cand in reversed(candidates):
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict):
                return obj
        except Exception:
            continue
    return None


# ---------------------------
# Memory helpers
# ---------------------------
def _save_conv(mem: dict, user_message: str, reply: str, user_id: str) -> None:
    mem.setdefault("conversations", [])
    mem["conversations"].append({"role": "user", "msg": (user_message or "")[:800]})
    mem["conversations"].append({"role": "assistant", "msg": (reply or "")[:800]})
    if len(mem["conversations"]) > 120:
        mem["conversations"] = mem["conversations"][-120:]
    save_memory(mem, user_id=user_id)


# ---------------------------
# Report normalization + CA context pack
# ---------------------------
def _normalize_report_result(engine_name: str, result: Dict[str, Any]) -> Dict[str, Any]:
    """
    Ensures we always present a consistent structure to the LLM and to our own
    post-processing, regardless of whether the report came from reports.get_latest
    or engine.run.
    """
    if not isinstance(result, dict):
        return {"ok": False, "engine_name": engine_name, "error": "invalid_result"}

    ok = bool(result.get("ok"))
    if "output" in result:
        return {
            "ok": ok,
            "engine_name": engine_name,
            "created_at": result.get("created_at"),
            "input_hash": result.get("input_hash"),
            "output": result.get("output"),
            "warnings": result.get("warnings") or [],
            "errors": result.get("errors") or [],
            "source": "reports.get_latest",
        }

    if "data" in result:
        return {
            "ok": ok,
            "engine_name": engine_name,
            "created_at": result.get("created_at"),
            "input_hash": result.get("input_hash"),
            "output": result.get("data"),
            "warnings": result.get("warnings") or [],
            "errors": result.get("errors") or [],
            "source": "engine.run",
        }

    return {
        "ok": ok,
        "engine_name": engine_name,
        "created_at": result.get("created_at"),
        "input_hash": result.get("input_hash"),
        "output": result,
        "warnings": result.get("warnings") or [],
        "errors": result.get("errors") or [],
        "source": "unknown",
    }


def _flatten(obj: Any, prefix: str = "", out: Optional[Dict[str, Any]] = None, max_items: int = 6000) -> Dict[str, Any]:
    """
    Flattens nested dict/list into a single dict of path -> value.
    Caps total items to avoid runaway expansions on big reports.
    """
    if out is None:
        out = {}
    if len(out) >= max_items:
        return out

    if isinstance(obj, dict):
        for k, v in obj.items():
            if len(out) >= max_items:
                break
            key = f"{prefix}.{k}" if prefix else str(k)
            _flatten(v, key, out, max_items=max_items)
        return out

    if isinstance(obj, list):
        for i, v in enumerate(obj[:200]):
            if len(out) >= max_items:
                break
            key = f"{prefix}[{i}]"
            _flatten(v, key, out, max_items=max_items)
        return out

    out[prefix or ""] = obj
    return out


def _is_number(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and not (isinstance(x, float) and (math.isnan(x) or math.isinf(x)))


def _extract_metric_by_regex(flat: Dict[str, Any], patterns: Iterable[str]) -> Optional[float]:
    for pat in patterns:
        rx = re.compile(pat, flags=re.IGNORECASE)
        for k, v in flat.items():
            if rx.search(k) and _is_number(v):
                return float(v)
    return None


def _auto_metrics_from_flat(flat: Dict[str, Any], contains_tokens: Iterable[str], max_items: int = 12) -> Dict[str, float]:
    """
    Fallback extractor: collect numeric leaves whose path contains a finance token.
    """
    toks = [t.lower() for t in contains_tokens]
    found: List[Tuple[str, float]] = []
    for k, v in flat.items():
        k2 = (k or "").lower()
        if not _is_number(v):
            continue
        if any(t in k2 for t in toks):
            found.append((k, float(v)))
    found_sorted = sorted(found, key=lambda kv: abs(kv[1]), reverse=True)
    out: Dict[str, float] = {}
    for k, v in found_sorted[:max_items]:
        out[f"auto.{k}"] = v
    return out


def _extract_top_named_amount_list(obj: Any) -> Optional[List[Dict[str, Any]]]:
    """
    Attempts to find list like [{"category":"...", "amount":123}, ...]
    """
    candidates: List[List[Dict[str, Any]]] = []

    def visit(x: Any) -> None:
        if isinstance(x, list) and x and all(isinstance(i, dict) for i in x[:20]):
            keysets = [set(d.keys()) for d in x[:20] if isinstance(d, dict)]
            common = set.intersection(*keysets) if keysets else set()
            name_key = None
            amt_key = None
            for nk in ["category", "ledger", "name", "particular", "account", "head"]:
                if nk in common:
                    name_key = nk
                    break
            for ak in ["amount", "amt", "value", "total", "balance"]:
                if ak in common:
                    amt_key = ak
                    break
            if name_key and amt_key:
                rows: List[Dict[str, Any]] = []
                for d in x:
                    name = d.get(name_key)
                    amt = d.get(amt_key)
                    if isinstance(name, str) and _is_number(amt):
                        rows.append({"name": name.strip(), "amount": float(amt)})
                if len(rows) >= 3:
                    candidates.append(rows)

        if isinstance(x, dict):
            for v in x.values():
                visit(v)
        elif isinstance(x, list):
            for v in x[:200]:
                visit(v)

    visit(obj)
    if not candidates:
        return None

    best = max(candidates, key=lambda rows: len(rows))
    return sorted(best, key=lambda r: abs(r["amount"]), reverse=True)[:8]


def _build_ca_context_pack(
    ws: Dict[str, Any],
    reports: Dict[str, Dict[str, Any]],
    preferred_language: str,
    intent: str,
    mood: str,
) -> Dict[str, Any]:
    ws_flags = ws.get("flags") or {}
    ws_counts = ws.get("counts") or {}

    metrics: Dict[str, Dict[str, Any]] = {}
    lists: Dict[str, Any] = {}
    notes: List[str] = []

    # Workspace facts
    metrics["ws.company_id"] = {"value": ws.get("company_id"), "format": "text", "label": "Company ID", "source": "workspace.status"}
    metrics["ws.fy"] = {"value": ws.get("fy"), "format": "text", "label": "Financial year", "source": "workspace.status"}
    metrics["ws.preferred_language"] = {"value": preferred_language, "format": "text", "label": "Preferred language", "source": "workspace.status"}
    metrics["ws.trial_balance_uploaded"] = {"value": bool(ws_flags.get("trial_balance_uploaded")), "format": "bool", "label": "Trial Balance uploaded", "source": "workspace.status"}
    metrics["ws.bank_uploaded"] = {"value": bool(ws_flags.get("bank_uploaded")), "format": "bool", "label": "Bank uploaded", "source": "workspace.status"}
    metrics["ws.books_uploaded"] = {"value": bool(ws_flags.get("books_uploaded")), "format": "bool", "label": "Books uploaded", "source": "workspace.status"}
    metrics["ws.recon_possible"] = {"value": bool(ws_flags.get("recon_possible")), "format": "bool", "label": "Reconciliation possible", "source": "workspace.status"}
    metrics["ws.tb_rows"] = {"value": int(ws_counts.get("tb_rows") or 0), "format": "number", "label": "TB rows", "source": "workspace.status"}
    metrics["ws.bank_lines"] = {"value": int(ws_counts.get("bank_lines") or 0), "format": "number", "label": "Bank lines", "source": "workspace.status"}
    metrics["ws.transactions"] = {"value": int(ws_counts.get("transactions") or 0), "format": "number", "label": "Book transactions", "source": "workspace.status"}
    metrics["ws.mappings"] = {"value": int(ws_counts.get("mappings") or 0), "format": "number", "label": "Mappings", "source": "workspace.status"}
    metrics["ws.input_hash"] = {"value": ws.get("input_hash"), "format": "text", "label": "Input hash", "source": "workspace.status"}

    # Financials
    fin = reports.get("financials.generate")
    if fin and fin.get("ok"):
        out = fin.get("output") or {}
        flat = _flatten(out)

        revenue = _extract_metric_by_regex(flat, [r"\bpnl\..*(total_)?revenue\b", r"\bsales\b", r"\bturnover\b", r"\b(total_)?revenue\b"])
        expenses = _extract_metric_by_regex(flat, [r"\bpnl\..*(total_)?expenses\b", r"\b(total_)?expenses\b", r"\btotal_expense\b"])
        net_profit = _extract_metric_by_regex(flat, [r"\bpnl\..*\bnet_profit\b", r"\bnet_profit\b", r"\bprofit_after_tax\b", r"\bpat\b"])
        gross_profit = _extract_metric_by_regex(flat, [r"\bpnl\..*\bgross_profit\b", r"\bgross_profit\b"])

        if revenue is not None:
            metrics["pnl.total_revenue"] = {"value": revenue, "format": "inr", "label": "Total revenue", "source": "financials.generate"}
        if expenses is not None:
            metrics["pnl.total_expenses"] = {"value": expenses, "format": "inr", "label": "Total expenses", "source": "financials.generate"}
        if net_profit is not None:
            metrics["pnl.net_profit"] = {"value": net_profit, "format": "inr", "label": "Net profit", "source": "financials.generate"}
        if gross_profit is not None:
            metrics["pnl.gross_profit"] = {"value": gross_profit, "format": "inr", "label": "Gross profit", "source": "financials.generate"}

        top = _extract_top_named_amount_list(out)
        if top:
            lists["financials.top_items"] = [{"name": r["name"], "amount": r["amount"]} for r in top]

        fallback_auto = _auto_metrics_from_flat(
            flat,
            contains_tokens=["revenue", "sales", "turnover", "expense", "profit", "asset", "liabil", "equity", "cash", "bank"],
            max_items=12,
        )
        for k, v in fallback_auto.items():
            fmt = "inr" if abs(v) >= 1.0 else "number"
            metrics.setdefault(k, {"value": v, "format": fmt, "label": k, "source": "financials.generate"})

    # Rules
    rules = reports.get("rules.checks")
    if rules and rules.get("ok"):
        out = rules.get("output") or {}
        flags = None
        if isinstance(out, dict):
            for k in ["flags", "red_flags", "issues", "alerts", "warnings"]:
                if isinstance(out.get(k), list):
                    flags = out.get(k)
                    break
        if flags is not None:
            metrics["rules.flags_count"] = {"value": int(len(flags)), "format": "number", "label": "Flags count", "source": "rules.checks"}
            lists["rules.flags"] = [str(x)[:220] for x in flags[:10]]

    # KPIs
    kpis = reports.get("analytics.kpis")
    if kpis and kpis.get("ok"):
        out = kpis.get("output") or {}
        flat = _flatten(out)
        for key_name, pats, fmt in [
            ("kpi.net_profit_margin", [r"net_profit_margin", r"profit_margin"], "percent"),
            ("kpi.gross_margin", [r"gross_margin"], "percent"),
            ("kpi.current_ratio", [r"current_ratio"], "number"),
        ]:
            v = _extract_metric_by_regex(flat, pats)
            if v is not None:
                metrics[key_name] = {"value": v, "format": fmt, "label": key_name.replace("_", " ").title(), "source": "analytics.kpis"}

    # Recon
    recon = reports.get("recon.bank_vs_books")
    if recon and recon.get("ok"):
        out = recon.get("output") or {}
        flat = _flatten(out)
        unmatched_bank = _extract_metric_by_regex(flat, [r"unmatched.*bank", r"bank.*unmatched", r"bank_unmatched"])
        unmatched_books = _extract_metric_by_regex(flat, [r"unmatched.*book", r"book.*unmatched", r"books_unmatched"])
        if unmatched_bank is not None:
            metrics["recon.unmatched_bank"] = {"value": unmatched_bank, "format": "number", "label": "Unmatched bank lines", "source": "recon.bank_vs_books"}
        if unmatched_books is not None:
            metrics["recon.unmatched_books"] = {"value": unmatched_books, "format": "number", "label": "Unmatched book transactions", "source": "recon.bank_vs_books"}

    if not ws_flags.get("trial_balance_uploaded"):
        notes.append("Trial Balance not uploaded: do not provide financial numbers.")
    if intent == "recon" and not ws_flags.get("recon_possible"):
        notes.append("Reconciliation needs BOTH bank statements and books transactions uploaded.")

    return {
        "ok": True,
        "intent": intent,
        "ws": {
            "company_id": ws.get("company_id"),
            "fy": ws.get("fy"),
            "preferred_language": preferred_language,
            "mood": mood,
            "flags": ws_flags,
            "counts": ws_counts,
            "input_hash": ws.get("input_hash"),
        },
        "metrics": metrics,
        "lists": lists,
        "notes": notes,
        "metric_keys": sorted(metrics.keys()),
        "report_status": {k: {"ok": bool(v.get("ok")), "source": v.get("source"), "created_at": v.get("created_at")} for k, v in reports.items()},
    }


# ---------------------------
# Rendering helpers (server-side)
# ---------------------------
def _inr_format(amount: float) -> str:
    neg = amount < 0
    n = abs(float(amount))
    s = f"{n:,.0f}"
    parts = s.split(".")[0].split(",")
    if len(parts) <= 2:
        out = ",".join(parts)
    else:
        last3 = parts[-1]
        rest = "".join(parts[:-1])
        pairs = []
        while len(rest) > 2:
            pairs.insert(0, rest[-2:])
            rest = rest[:-2]
        if rest:
            pairs.insert(0, rest)
        out = ",".join(pairs + [last3])
    return ("-₹" if neg else "₹") + out


def _format_value(value: Any, fmt: str) -> str:
    if fmt == "text":
        return str(value or "")
    if fmt == "bool":
        return "true" if bool(value) else "false"
    if fmt == "number":
        if _is_number(value):
            return f"{float(value):,.2f}".rstrip("0").rstrip(".")
        return ""
    if fmt == "percent":
        if _is_number(value):
            v = float(value)
            if abs(v) <= 1.0:
                v = v * 100.0
            s = f"{v:.1f}".rstrip("0").rstrip(".")
            return s + "%"
        return ""
    if fmt == "inr":
        if _is_number(value):
            return _inr_format(float(value))
        return ""
    return str(value or "")


def _get_metric_value(context: Dict[str, Any], key: str) -> Any:
    m = (context.get("metrics") or {}).get(key) or {}
    return m.get("value")


def _get_metric_format(context: Dict[str, Any], key: str) -> str:
    m = (context.get("metrics") or {}).get(key) or {}
    return m.get("format") or "text"


def _contains_raw_numeric_leak(s: str) -> bool:
    if not s:
        return False
    txt = s.strip()
    if re.search(r"(₹|inr\b|rs\.?\b)", txt, flags=re.IGNORECASE):
        return True
    if re.search(r"\d+(\.\d+)?\s*%", txt):
        return True
    if re.search(r"\d{1,3}(,\d{2,3}){2,}", txt):
        return True
    if re.search(r"\b\d{5,}\b", txt):
        return True
    return False


def _validate_final_payload(final: Dict[str, Any], context: Dict[str, Any], tb_uploaded: bool, intent: str) -> Tuple[bool, List[str]]:
    errors: List[str] = []

    mode = (final.get("mode") or "").strip().lower() or "general"
    if final.get("type") != "final":
        errors.append("type must be 'final'.")

    if mode not in {"small_talk", "ca_guidance", "general"}:
        errors.append("mode must be one of: small_talk | ca_guidance | general.")

    if intent in {"finance", "recon", "rules", "kpi"} and tb_uploaded and mode != "ca_guidance":
        errors.append("For finance/recon/rules/kpi queries with data available, mode must be ca_guidance.")

    if _contains_raw_numeric_leak(str(final.get("summary") or "")):
        errors.append("summary contains raw numeric/currency/percentage values. Use metric keys instead.")

    for field in ["observations", "recommendations", "questions"]:
        items = final.get(field) or []
        if not isinstance(items, list):
            errors.append(f"{field} must be a list.")
            continue
        for i, it in enumerate(items[:30]):
            if _contains_raw_numeric_leak(str(it or "")):
                errors.append(f"{field}[{i}] contains raw numeric/currency/percentage values. Use metric keys instead.")

    if mode == "ca_guidance" and tb_uploaded:
        metrics = final.get("metrics") or []
        ratios = final.get("ratios") or []
        recs = final.get("recommendations") or []

        if not isinstance(metrics, list) or len(metrics) < 2:
            errors.append("In ca_guidance mode with TB uploaded, include at least 2 metrics.")
        if not isinstance(ratios, list) or len(ratios) < 1:
            errors.append("In ca_guidance mode with TB uploaded, include at least 1 ratio.")
        if not isinstance(recs, list) or not (4 <= len(recs) <= 8):
            errors.append("In ca_guidance mode, include 4–8 actionable recommendations.")

        ctx_keys = set((context.get("metrics") or {}).keys())
        for m in metrics[:20]:
            if not isinstance(m, dict):
                errors.append("Each metrics item must be an object.")
                continue
            k = (m.get("key") or "").strip()
            if not k:
                errors.append("metrics[].key is required.")
            elif k not in ctx_keys:
                errors.append(f"Unknown metric key: {k}")

        for r in ratios[:20]:
            if not isinstance(r, dict):
                errors.append("Each ratios item must be an object.")
                continue
            nk = (r.get("numerator_key") or "").strip()
            dk = (r.get("denominator_key") or "").strip()
            if not nk or not dk:
                errors.append("ratios[].numerator_key and ratios[].denominator_key are required.")
            else:
                if nk not in ctx_keys:
                    errors.append(f"Unknown numerator_key: {nk}")
                if dk not in ctx_keys:
                    errors.append(f"Unknown denominator_key: {dk}")

    return (len(errors) == 0), errors


def _render_final_answer(final: Dict[str, Any], context: Dict[str, Any]) -> str:
    mode = (final.get("mode") or "general").strip().lower()
    starter = "I'm your AI CA Copilot (CA-style)."

    if mode == "small_talk":
        summary = str(final.get("summary") or "").strip() or "Hi! How can I help you today?"
        return f"{starter} {summary}".strip()

    if mode == "general":
        summary = str(final.get("summary") or "").strip() or "Tell me what you need help with, and I'll guide you professionally."
        return f"{starter}\n\n{summary}".strip()

    lines: List[str] = [starter]

    tb_uploaded = bool(((context.get("ws") or {}).get("flags") or {}).get("trial_balance_uploaded"))
    if not tb_uploaded:
        lines.append("")
        lines.append("To give CA-style guidance with exact numbers, please upload your Trial Balance (TB) for the selected company & FY.")
        lines.append("Once TB is uploaded, I can draft P&L, Balance Sheet, and KPIs without guessing any figures.")
        lines.append("")
        lines.append("Note: This is an AI assistant; please review drafts before filing/signing.")
        return "\n".join(lines).strip()

    summary = str(final.get("summary") or "").strip()
    if summary:
        lines.extend(["", summary])

    metrics = final.get("metrics") or []
    if metrics:
        lines.append("")
        lines.append("Key numbers (from your uploaded data):")
        for m in metrics:
            if not isinstance(m, dict):
                continue
            k = (m.get("key") or "").strip()
            label = (m.get("label") or k)
            fmt = (m.get("format") or _get_metric_format(context, k))
            val = _get_metric_value(context, k)
            rendered = _format_value(val, fmt)
            if rendered:
                lines.append(f"- {label}: {rendered}")

    ratios = final.get("ratios") or []
    if ratios:
        lines.append("")
        lines.append("Key ratios:")
        for r in ratios:
            if not isinstance(r, dict):
                continue
            label = (r.get("label") or "Ratio").strip()
            nk = (r.get("numerator_key") or "").strip()
            dk = (r.get("denominator_key") or "").strip()
            fmt = (r.get("format") or "percent").strip().lower()

            num = _get_metric_value(context, nk)
            den = _get_metric_value(context, dk)

            ratio_val = None
            if _is_number(num) and _is_number(den) and float(den) != 0.0:
                ratio_val = float(num) / float(den)

            rendered = _format_value(ratio_val, fmt)
            if rendered:
                lines.append(f"- {label}: {rendered}")

    obs = final.get("observations") or []
    if obs:
        lines.append("")
        lines.append("What this indicates:")
        for o in obs[:10]:
            s = str(o or "").strip()
            if s:
                lines.append(f"- {s}")

    recs = final.get("recommendations") or []
    if recs:
        lines.append("")
        lines.append("CA recommendations (actionable):")
        for r in recs[:10]:
            s = str(r or "").strip()
            if s:
                lines.append(f"- {s}")

    qs = final.get("questions") or []
    if qs:
        lines.append("")
        lines.append("Quick questions so I can guide better:")
        for q in qs[:6]:
            s = str(q or "").strip()
            if s:
                lines.append(f"- {s}")

    lines.append("")
    lines.append("Note: This is a draft analysis based on uploaded data and should be reviewed before filing/signing.")
    return "\n".join(lines).strip()


# ---------------------------
# Agent loop (tool calling + validation)
# ---------------------------
def _agent_loop(
    db: Session,
    context_header: str,
    working_conv: List[Dict[str, Any]],
    user_message: str,
    context_pack: Dict[str, Any],
    intent: str,
    max_steps: int = 6,
    image_path: Optional[str] = None,
) -> Tuple[str, List[Dict[str, Any]], str]:
    tool_trace: List[Dict[str, Any]] = []
    last_raw = ""
    sys_prompt = SYSTEM_PROMPT_TOOLS + context_header

    working_conv.append({
        "role": "tool",
        "name": "ca.context",
        "msg": json.dumps(context_pack, ensure_ascii=False, default=str),
    })

    for step in range(max_steps):
        msgs = build_messages(
            system_prompt=sys_prompt,
            conversation=working_conv,
            user_message=user_message if step == 0 else "Use TOOL_RESULT and respond. Output ONLY JSON per protocol.",
            image_path=image_path,
        )

        raw = call_llm(msgs)
        last_raw = raw

        parsed = _parse_model_json(raw)
        if not parsed:
            working_conv.append({"role": "assistant", "msg": "[FORMAT_ERROR] Return ONLY valid JSON per protocol."})
            continue

        if parsed.get("type") == "tool_call":
            tool = (parsed.get("tool") or "").strip()
            args = parsed.get("args") or {}
            if not isinstance(args, dict):
                args = {}

            result = dispatch_tool(db, tool, args)

            tool_trace.append({
                "step": step + 1,
                "tool": tool,
                "args": args,
                "result_ok": bool(result.get("ok")),
            })

            working_conv.append({
                "role": "tool",
                "name": tool,
                "msg": json.dumps(result, ensure_ascii=False, default=str)
            })
            continue

        if parsed.get("type") == "final":
            tb_uploaded = bool(((context_pack.get("ws") or {}).get("flags") or {}).get("trial_balance_uploaded"))
            ok, errors = _validate_final_payload(parsed, context_pack, tb_uploaded=tb_uploaded, intent=intent)
            if not ok:
                working_conv.append({
                    "role": "tool",
                    "name": "validator.error",
                    "msg": json.dumps({"ok": False, "errors": errors}, ensure_ascii=False),
                })
                working_conv.append({
                    "role": "assistant",
                    "msg": "Your FINAL JSON failed validation. Fix errors from TOOL_RESULT name=validator.error and return ONLY valid JSON final per protocol."
                })
                continue

            rendered = _render_final_answer(parsed, context_pack)
            return rendered, tool_trace, last_raw

        working_conv.append({"role": "assistant", "msg": "[FORMAT_ERROR] JSON must be type=tool_call or type=final."})

    return "I couldn’t complete this cleanly. Please retry.", tool_trace, last_raw


def chat_with_tools(
    db: Session,
    user_message: str,
    company_id: str,
    fy: str,
    user_id: str = "anonymous",
    user_ip: str = "anonymous",
    image_path: Optional[str] = None,
    language: Optional[str] = None,
    debug: bool = False,
) -> Tuple[str, Dict[str, Any]]:

    user_message = _clean_text(user_message)
    if not user_message:
        return "Your message looks empty — ask me anything.", {"error": "empty"}

    if is_user_rate_limited(user_ip, limit=20, period=60):
        return "You’re sending messages too fast — please retry in a minute.", {"error": "rate_limited"}

    if fast_harm_check(user_message):
        return CRISIS_RESPONSES.get("harm", "Let’s switch topics."), {"error": "fast_harm"}

    is_harmful, harm_cat = detect_harm_category(user_message)
    if is_harmful:
        if detect_suicide_emergency(user_message):
            return CRISIS_RESPONSES.get("suicide_emergency", CRISIS_RESPONSES["suicide"]), {"error": "suicide_emergency"}
        return CRISIS_RESPONSES.get(harm_cat or "harm", CRISIS_RESPONSES.get("harm", "Let’s switch topics.")), {"error": "harm"}

    if contains_jailbreak_or_ooc(user_message):
        return DEFLECTION_RESPONSE, {"error": "jailbreak"}

    if is_abusive(user_message):
        return "I’ll help, but keep it respectful.", {"error": "abusive"}

    mem = load_memory(user_id=user_id)
    mood = detect_mood(user_message)

    lang_req = _detect_language_request(user_message)
    prefs = mem.setdefault("user_prefs", {})
    if language:
        prefs["language"] = language.lower().strip()
    if lang_req:
        prefs["language"] = lang_req
    preferred_language = (prefs.get("language") or "english").lower()

    cache_key = make_cache_key(user_message, user_id, mem)
    if _is_small_talk(user_message):
        cached = get_cached_response(cache_key)
        if cached:
            return cached, {"cached": True} if debug else {}

    if not company_id or not fy:
        reply = polish_reply(
            "Workspace not set. Please select Company + FY in Workspace, then upload Trial Balance to get CA-style reporting.",
            mood=mood
        )
        _save_conv(mem, user_message, reply, user_id)
        return reply, {"error": "missing_workspace"} if debug else {}

    ws = dispatch_tool(db, "workspace.status", {"company_id": company_id, "fy": fy})
    flags = ws.get("flags") or {}
    counts = ws.get("counts") or {}
    tb_uploaded = bool(flags.get("trial_balance_uploaded"))

    intent = _detect_intent(user_message)

    reports: Dict[str, Dict[str, Any]] = {}
    input_hash = ws.get("input_hash")

    def get_or_run(engine_name: str) -> Dict[str, Any]:
        latest = dispatch_tool(db, "reports.get_latest", {
            "engine_name": engine_name, "company_id": company_id, "fy": fy, "input_hash": input_hash
        })
        if not latest.get("ok"):
            latest = dispatch_tool(db, "engine.run", {
                "engine_name": engine_name, "company_id": company_id, "fy": fy, "params": {}, "input_hash": input_hash
            })
        return _normalize_report_result(engine_name, latest)

    attach_reports = tb_uploaded and _should_attach_reports(user_message)

    if attach_reports:
        reports["financials.generate"] = get_or_run("financials.generate")

        if intent in {"finance", "rules", "kpi"} or any(h in user_message.lower() for h in (RULES_HINTS + KPI_HINTS)):
            reports["rules.checks"] = get_or_run("rules.checks")
            reports["analytics.kpis"] = get_or_run("analytics.kpis")

        if intent == "recon" and bool(flags.get("recon_possible")):
            reports["recon.bank_vs_books"] = get_or_run("recon.bank_vs_books")

    context_header = (
        "\n\n[WORKSPACE]\n"
        f"company_id: {company_id}\n"
        f"fy: {fy}\n"
        f"preferred_language: {preferred_language}\n"
        f"trial_balance_uploaded: {str(tb_uploaded).lower()}\n"
        f"bank_uploaded: {str(bool(flags.get('bank_uploaded'))).lower()}\n"
        f"books_uploaded: {str(bool(flags.get('books_uploaded'))).lower()}\n"
        f"recon_possible: {str(bool(flags.get('recon_possible'))).lower()}\n"
        f"tb_rows: {int(counts.get('tb_rows') or 0)}\n"
        f"bank_lines: {int(counts.get('bank_lines') or 0)}\n"
        f"transactions: {int(counts.get('transactions') or 0)}\n"
        f"mappings: {int(counts.get('mappings') or 0)}\n"
        "\n[INTENT]\n"
        f"intent: {intent}\n"
        f"attach_reports: {str(bool(attach_reports)).lower()}\n"
        "IMPORTANT: Output ONLY JSON as instructed. Do not print raw numbers; use metric keys from ca.context.\n"
    )

    recent_conv = mem.get("conversations", [])[-10:]
    working_conv: List[Dict[str, Any]] = list(recent_conv)

    working_conv.append({"role": "tool", "name": "tools.list", "msg": json.dumps(dispatch_tool(db, "tools.list", {}), ensure_ascii=False, default=str)})
    working_conv.append({"role": "tool", "name": "workspace.status", "msg": json.dumps(ws, ensure_ascii=False, default=str)})

    context_pack = _build_ca_context_pack(ws=ws, reports=reports, preferred_language=preferred_language, intent=intent, mood=mood)

    answer, tool_trace, last_raw = _agent_loop(
        db=db,
        context_header=context_header,
        working_conv=working_conv,
        user_message=user_message,
        context_pack=context_pack,
        intent=intent,
        max_steps=6,
        image_path=image_path,
    )

    try:
        if detect_dependency(answer):
            answer = CRISIS_RESPONSES.get("dependency", answer)
    except Exception:
        pass

    reply = polish_reply(answer, mood=mood)

    if _is_small_talk(user_message):
        set_cached_response(cache_key, reply, ttl=600)

    _save_conv(mem, user_message, reply, user_id)

    dbg = {
        "tool_trace": tool_trace,
        "last_raw": last_raw,
        "attach_reports": attach_reports,
        "intent": intent,
        "metric_keys": context_pack.get("metric_keys")
    } if debug else {}
    return reply, dbg
