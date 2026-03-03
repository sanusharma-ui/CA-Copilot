# backend/services/llm/orchestrator.py
from __future__ import annotations
import json
import logging
import re
from enum import Enum
from typing import Any, Dict, Optional, Tuple, List

from sqlalchemy.orm import Session

from backend.config import settings
from backend.services.llm.prompts import SYSTEM_PROMPT_GENERAL, SYSTEM_PROMPT_TOOLS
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


class Intent(str, Enum):
    GENERAL = "general"
    STRATEGY = "strategy"
    DATA = "data"


# Broad triggers so "show my profit" never goes to GENERAL/STRATEGY accidentally
DATA_TRIGGERS = [
    "show", "dikhao", "batao", "kitna", "number", "amount", "total",
    "profit", "loss", "p&l", "pnl", "revenue", "sales", "income",
    "expense", "expenses", "opex", "operating", "balance sheet",
    "assets", "liabilities", "trial balance", "tb", "ledger",
    "gst", "tds", "tax", "reconcile", "reconciliation", "bank",
    "statement", "cash flow", "cashflow", "report", "kpi", "ratio",
    "unmapped", "mapping"
]

STRATEGY_KEYWORDS = [
    "how", "kaise", "tips", "strategy", "improve", "increase", "reduce", "optimize",
    "suggest", "advice", "guide", "best way", "recommend"
]

GENERAL_PATTERNS = [
    r"^hi\b", r"^hello\b", r"^hey\b", r"^hii\b",
    r"^kon ho\b", r"^who are you\b", r"^what are you\b",
    r"\bthank(s| you)\b", r"\bok\b", r"\bacha\b"
]

LANG_PREF_PATTERNS = [
    (r"\bhinglish\b", "hinglish"),
    (r"\bhindi\b", "hindi"),
    (r"\benglish\b", "english"),
]


def _clean_text(s: str) -> str:
    return (s or "").strip()


def _detect_intent(text: str) -> Intent:
    t = _clean_text(text).lower()

    for rx in GENERAL_PATTERNS:
        if re.search(rx, t):
            return Intent.GENERAL

    if any(k in t for k in DATA_TRIGGERS):
        return Intent.DATA

    if any(k in t for k in STRATEGY_KEYWORDS):
        return Intent.STRATEGY

    return Intent.GENERAL


def _detect_language_request(text: str) -> Optional[str]:
    t = _clean_text(text).lower()
    for rx, lang in LANG_PREF_PATTERNS:
        if re.search(rx, t):
            return lang
    return None


def _iter_json_objects(s: str) -> List[str]:
    """Extract JSON objects even if model adds extra text."""
    if not s:
        return []
    txt = s.strip()
    txt = txt.replace("```json", "").replace("```", "").strip()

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


def _extract_protocol_json(raw: str) -> Optional[Dict[str, Any]]:
    candidates = _iter_json_objects(raw)
    for cand in reversed(candidates):
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict) and obj.get("type") in ("tool_call", "final"):
                return obj
        except Exception:
            continue
    return None


def _is_greeting_like(text: str) -> bool:
    t = _clean_text(text).lower()
    return len(t) <= 40 and any(re.search(rx, t) for rx in GENERAL_PATTERNS)


def _money(x: Any) -> str:
    try:
        # feel free to switch to ₹ or your preferred formatting
        return f"₹{int(round(float(x))):,}"
    except Exception:
        return str(x)


def _answer_from_financials(user_message: str, report: Dict[str, Any], fy: str) -> Optional[str]:
    """
    Deterministic (NO LLM) answer from financials.generate output.
    Expects report to be either:
      - reports.get_latest => {"ok":True, "output": {...}}
      - engine.run => {"ok":True, "data": {...}}
    """
    t = (user_message or "").lower()

    payload = None
    if report.get("ok"):
        payload = report.get("output") or report.get("data")
    if not isinstance(payload, dict):
        return None

    pnl = payload.get("pnl") or {}
    bs = payload.get("balance_sheet") or {}
    unmapped = payload.get("unmapped_ledgers") or []

    pnl_tot = pnl.get("totals") or {}
    inc_cat = pnl.get("income_by_category") or {}
    exp_cat = pnl.get("expense_by_category") or {}

    bs_tot = bs.get("totals") or {}
    assets = bs.get("assets_by_category") or {}
    liab = bs.get("liabilities_by_category") or {}
    eq = bs.get("equity_by_category") or {}
    diff = bs.get("difference")

    # PROFIT
    if any(k in t for k in ["profit", "p&l", "pnl", "net profit", "profits"]):
        return (
            f"FY {fy} profit summary:\n"
            f"- Total Income: {_money(pnl_tot.get('total_income'))}\n"
            f"- Total Expenses: {_money(pnl_tot.get('total_expense'))}\n"
            f"- Net Profit: {_money(pnl_tot.get('profit'))}"
        )

    # OPERATING EXPENSES / OPEX
    if any(k in t for k in ["operating expenses", "opex", "operating expense"]):
        opx = exp_cat.get("Operating Expenses")
        if opx is None:
            return (
                f"I checked your FY {fy} P&L categories, but 'Operating Expenses' isn't present as a separate bucket.\n"
                f"Available expense categories: {', '.join(exp_cat.keys()) or 'None'}"
            )
        return f"Your Operating Expenses (FY {fy}) are {_money(opx)}."

    # REVENUE / INCOME
    if any(k in t for k in ["revenue", "sales", "income"]):
        return (
            f"Your Total Income for FY {fy} is {_money(pnl_tot.get('total_income'))}.\n"
            f"Breakdown: " + (", ".join([f"{k} {_money(v)}" for k, v in inc_cat.items()]) or "N/A")
        )

    # BALANCE SHEET
    if any(k in t for k in ["balance sheet", "assets", "liabilities", "equity"]):
        out = [
            f"Balance Sheet snapshot (FY {fy}):",
            f"- Total Assets: {_money(bs_tot.get('total_assets'))}",
            f"- Total Liabilities: {_money(bs_tot.get('total_liabilities'))}",
            f"- Total Equity: {_money(bs_tot.get('total_equity'))}",
        ]
        if diff is not None:
            out.append(f"- Balance difference (should be near 0): {_money(diff)}")
            out.append("Large difference typically indicates mapping/classification issues.")
        if unmapped:
            out.append("\nUnmapped ledgers (please map these):")
            for u in unmapped[:10]:
                out.append(f"- {u.get('ledger')} : {_money(u.get('net_dr'))}")
        return "\n".join(out)

    # UNMAPPED LEDGERS
    if any(k in t for k in ["unmapped", "mapping", "not mapped"]):
        if not unmapped:
            return f"Good news — no unmapped ledgers found in FY {fy}."
        out = [f"Unmapped ledgers found in FY {fy} (please map them):"]
        for u in unmapped[:15]:
            out.append(f"- {u.get('ledger')} : {_money(u.get('net_dr'))}")
        return "\n".join(out)

    # default: no deterministic match
    return None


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

    # Rate limit
    if is_user_rate_limited(user_ip, limit=20, period=60):
        return "You’re sending messages too fast — please retry in a minute.", {"error": "rate_limited"}

    # Safety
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
        return "Let’s keep it respectful — I’ll help you, just keep the tone normal.", {"error": "abusive"}

    mem = load_memory(user_id=user_id)
    mood = detect_mood(user_message)

    # language pref (default english)
    lang_req = _detect_language_request(user_message)
    prefs = mem.setdefault("user_prefs", {})
    if language:
        prefs["language"] = language.lower().strip()
    if lang_req:
        prefs["language"] = lang_req
    preferred_language = (prefs.get("language") or "english").lower()

    intent = _detect_intent(user_message)

    # cache only greetings
    cache_key = make_cache_key(user_message, user_id, mem)
    if intent == Intent.GENERAL and _is_greeting_like(user_message):
        cached = get_cached_response(cache_key)
        if cached:
            return cached, {"cached": True} if debug else {}

    context_header = f"\n\n[WORKSPACE]\ncompany_id: {company_id}\nfy: {fy}\npreferred_language: {preferred_language}\n"

    recent_conv = mem.get("conversations", [])[-10:]
    working_conv: List[Dict[str, Any]] = list(recent_conv)

    tool_trace: List[Dict[str, Any]] = []
    last_raw: Optional[str] = None

    # ----------------------------
    # PATH 1: Normal chat + strategy (no tools)
    # ----------------------------
    if intent in (Intent.GENERAL, Intent.STRATEGY):
        sys_prompt = SYSTEM_PROMPT_GENERAL + context_header
        msgs = build_messages(sys_prompt, working_conv, user_message, image_path=image_path)

        try:
            raw = call_llm(msgs)
        except Exception as e:
            reply = "I’m having trouble reaching the LLM service right now. Please retry in a moment."
            return reply, {"error": str(e)} if debug else {}

        parsed = _extract_protocol_json(raw)
        final_answer = (parsed.get("answer") if parsed and parsed.get("type") == "final" else raw) or ""
        final_answer = final_answer.strip()

        try:
            if detect_dependency(final_answer):
                final_answer = CRISIS_RESPONSES.get("dependency", final_answer)
        except Exception:
            pass

        reply = polish_reply(final_answer, mood=mood)

        if _is_greeting_like(user_message):
            set_cached_response(cache_key, reply, ttl=600)

        mem["conversations"].append({"role": "user", "msg": user_message[:800]})
        mem["conversations"].append({"role": "assistant", "msg": reply[:800]})
        if len(mem["conversations"]) > 120:
            mem["conversations"] = mem["conversations"][-120:]
        save_memory(mem, user_id=user_id)

        dbg = {"intent": intent, "preferred_language": preferred_language} if debug else {}
        return reply, dbg

    # ----------------------------
    # PATH 2: Data queries (DETERMINISTIC FIRST)
    # ----------------------------
    if not company_id or not fy:
        reply = "To fetch exact numbers, please set Workspace (Company + FY) and upload at least a Trial Balance CSV."
        return reply, {"intent": intent, "error": "missing_workspace"} if debug else {}

    sys_prompt = SYSTEM_PROMPT_TOOLS + context_header

    # 1) PREFETCH report WITHOUT asking LLM to plan tools
    prefetch = dispatch_tool(db, "reports.get_latest", {
        "engine_name": "financials.generate",
        "company_id": company_id,
        "fy": fy
    })
    if not prefetch.get("ok"):
        prefetch = dispatch_tool(db, "engine.run", {
            "engine_name": "financials.generate",
            "company_id": company_id,
            "fy": fy,
            "params": {}
        })

    tool_trace.append({
        "step": 0,
        "tool": "financials.generate(prefetch)",
        "args": {"company_id": company_id, "fy": fy},
        "ok": bool(prefetch.get("ok")),
    })

    # Add tool output into convo (NOTE: your build_messages must NOT send role="tool" to Groq;
    # it should wrap as assistant text like [TOOL_RESULT ...])
    working_conv.append({
        "role": "tool",
        "name": "financials.generate",
        "msg": json.dumps(prefetch, ensure_ascii=False, default=str)
    })

    # 2) Deterministic answer fallback (even if LLM dies)
    deterministic = _answer_from_financials(user_message, prefetch, fy)

    # 3) Use LLM ONLY to phrase nicely (optional). Force final JSON only.
    max_steps = 2  # keep it tight: we already have data
    user_msg = (
        f"User question: {user_message}\n"
        f"Workspace: company_id={company_id}, fy={fy}\n"
        f"Use the TOOL_RESULT above as ground truth.\n"
        f"Output ONLY JSON final per protocol."
    )

    final_answer: Optional[str] = None

    for step in range(max_steps):
        msgs = build_messages(
            system_prompt=sys_prompt,
            conversation=working_conv,
            user_message=user_msg if step == 0 else "Use TOOL_RESULT and respond. Output ONLY JSON final.",
            image_path=image_path if step == 0 else None,
        )

        try:
            raw = call_llm(msgs)  # keep your existing call; if you added temp override, set temp=0 here
        except Exception as e:
            last_raw = f"LLM_ERROR: {e}"
            final_answer = deterministic or "I generated your report, but couldn’t format the reply right now. Please retry."
            break

        last_raw = raw
        parsed = _extract_protocol_json(raw)

        if not parsed:
            # If model didn't follow protocol, retry once then fallback
            if step == max_steps - 1:
                final_answer = deterministic or raw.strip()
                break
            working_conv.append({"role": "assistant", "msg": "[FORMAT_ERROR] Return ONLY valid JSON final per protocol."})
            continue

        if parsed.get("type") == "final":
            final_answer = (parsed.get("answer") or "").strip()
            break

        # Ignore any tool_call attempts (we already prefetched deterministically)
        if parsed.get("type") == "tool_call":
            working_conv.append({"role": "assistant", "msg": "[IGNORED] Use TOOL_RESULT and return final JSON only."})
            continue

        if step == max_steps - 1:
            final_answer = deterministic or "I hit an unexpected response format. Please retry."
            break

    if not final_answer:
        final_answer = deterministic or (
            "I generated your financials report, but couldn’t format the response cleanly. Please retry."
        )

    try:
        if detect_dependency(final_answer):
            final_answer = CRISIS_RESPONSES.get("dependency", final_answer)
    except Exception:
        pass

    reply = polish_reply(final_answer, mood=mood)

    mem["conversations"].append({"role": "user", "msg": user_message[:800]})
    mem["conversations"].append({"role": "assistant", "msg": reply[:800]})
    if len(mem["conversations"]) > 120:
        mem["conversations"] = mem["conversations"][-120:]
    save_memory(mem, user_id=user_id)

    dbg = {"intent": intent, "preferred_language": preferred_language, "tool_trace": tool_trace, "last_raw": last_raw} if debug else {}
    return reply, dbg


# # backend/services/llm/orchestrator.py
# from __future__ import annotations
# import json
# import logging
# import re
# from enum import Enum
# from typing import Any, Dict, Optional, Tuple, List

# from sqlalchemy.orm import Session

# from backend.config import settings
# from backend.services.llm.prompts import SYSTEM_PROMPT_GENERAL, SYSTEM_PROMPT_TOOLS
# from backend.services.llm.responder import build_messages, call_llm
# from backend.services.llm.tools import dispatch_tool
# from backend.services.memory.store import load_memory, save_memory
# from backend.services.memory.cache import make_cache_key, get_cached_response, set_cached_response
# from backend.services.memory.ratelimit import is_user_rate_limited

# from backend.services.safety.safety_engine import (
#     detect_mood,
#     fast_harm_check,
#     detect_harm_category,
#     detect_suicide_emergency,
#     detect_dependency,
#     contains_jailbreak_or_ooc,
#     is_abusive,
#     polish_reply,
#     DEFLECTION_RESPONSE,
#     CRISIS_RESPONSES,
# )

# logger = logging.getLogger(__name__)


# class Intent(str, Enum):
#     GENERAL = "general"
#     STRATEGY = "strategy"
#     DATA = "data"


# # Broad triggers so "show my profit" never goes to GENERAL/STRATEGY accidentally
# DATA_TRIGGERS = [
#     "show", "dikhao", "batao", "kitna", "number", "amount", "total",
#     "profit", "loss", "p&l", "pnl", "revenue", "sales", "income",
#     "expense", "expenses", "opex", "operating", "balance sheet",
#     "assets", "liabilities", "trial balance", "tb", "ledger",
#     "gst", "tds", "tax", "reconcile", "reconciliation", "bank",
#     "statement", "cash flow", "cashflow", "report", "kpi", "ratio",
#     "unmapped", "mapping"
# ]

# STRATEGY_KEYWORDS = [
#     "how", "kaise", "tips", "strategy", "improve", "increase", "reduce", "optimize",
#     "suggest", "advice", "guide", "best way", "recommend"
# ]

# GENERAL_PATTERNS = [
#     r"^hi\b", r"^hello\b", r"^hey\b", r"^hii\b",
#     r"^kon ho\b", r"^who are you\b", r"^what are you\b",
#     r"\bthank(s| you)\b", r"\bok\b", r"\bacha\b"
# ]

# LANG_PREF_PATTERNS = [
#     (r"\bhinglish\b", "hinglish"),
#     (r"\bhindi\b", "hindi"),
#     (r"\benglish\b", "english"),
# ]


# def _clean_text(s: str) -> str:
#     return (s or "").strip()


# def _detect_intent(text: str) -> Intent:
#     t = _clean_text(text).lower()

#     for rx in GENERAL_PATTERNS:
#         if re.search(rx, t):
#             return Intent.GENERAL

#     if any(k in t for k in DATA_TRIGGERS):
#         return Intent.DATA

#     if any(k in t for k in STRATEGY_KEYWORDS):
#         return Intent.STRATEGY

#     return Intent.GENERAL


# def _detect_language_request(text: str) -> Optional[str]:
#     t = _clean_text(text).lower()
#     for rx, lang in LANG_PREF_PATTERNS:
#         if re.search(rx, t):
#             return lang
#     return None


# def _iter_json_objects(s: str) -> List[str]:
#     """Extract JSON objects even if model adds extra text."""
#     if not s:
#         return []
#     txt = s.strip()
#     txt = txt.replace("```json", "").replace("```", "").strip()

#     objs: List[str] = []
#     depth = 0
#     start = None
#     in_str = False
#     esc = False

#     for i, ch in enumerate(txt):
#         if in_str:
#             if esc:
#                 esc = False
#             elif ch == "\\":
#                 esc = True
#             elif ch == '"':
#                 in_str = False
#             continue

#         if ch == '"':
#             in_str = True
#             continue

#         if ch == "{":
#             if depth == 0:
#                 start = i
#             depth += 1
#         elif ch == "}":
#             if depth > 0:
#                 depth -= 1
#                 if depth == 0 and start is not None:
#                     objs.append(txt[start:i + 1])
#                     start = None

#     return objs


# def _extract_protocol_json(raw: str) -> Optional[Dict[str, Any]]:
#     candidates = _iter_json_objects(raw)
#     for cand in reversed(candidates):
#         try:
#             obj = json.loads(cand)
#             if isinstance(obj, dict) and obj.get("type") in ("tool_call", "final"):
#                 return obj
#         except Exception:
#             continue
#     return None


# def _is_greeting_like(text: str) -> bool:
#     t = _clean_text(text).lower()
#     return len(t) <= 40 and any(re.search(rx, t) for rx in GENERAL_PATTERNS)


# def _money(x: Any) -> str:
#     try:
#         return f"₹{int(round(float(x))):,}"
#     except Exception:
#         return str(x)


# def _answer_from_financials(user_message: str, report: Dict[str, Any], fy: str) -> Optional[str]:
#     """
#     Deterministic (NO LLM) answer from financials.generate output.
#     """
#     t = (user_message or "").lower()

#     payload = None
#     if report.get("ok"):
#         payload = report.get("output") or report.get("data")
#     if not isinstance(payload, dict):
#         return None

#     pnl = payload.get("pnl") or {}
#     bs = payload.get("balance_sheet") or {}
#     unmapped = payload.get("unmapped_ledgers") or []

#     pnl_tot = pnl.get("totals") or {}
#     inc_cat = pnl.get("income_by_category") or {}
#     exp_cat = pnl.get("expense_by_category") or {}

#     bs_tot = bs.get("totals") or {}
#     diff = bs.get("difference")

#     # PROFIT
#     if any(k in t for k in ["profit", "p&l", "pnl", "net profit", "profits"]):
#         return (
#             f"FY {fy} profit summary:\n"
#             f"- Total Income: {_money(pnl_tot.get('total_income'))}\n"
#             f"- Total Expenses: {_money(pnl_tot.get('total_expense'))}\n"
#             f"- Net Profit: {_money(pnl_tot.get('profit'))}"
#         )

#     # OPERATING EXPENSES / OPEX
#     if any(k in t for k in ["operating expenses", "opex", "operating expense"]):
#         opx = exp_cat.get("Operating Expenses")
#         if opx is None:
#             return (
#                 f"I checked your FY {fy} P&L categories, but 'Operating Expenses' isn't present as a separate bucket.\n"
#                 f"Available expense categories: {', '.join(exp_cat.keys()) or 'None'}"
#             )
#         return f"Your Operating Expenses (FY {fy}) are {_money(opx)}."

#     # REVENUE / INCOME
#     if any(k in t for k in ["revenue", "sales", "income"]):
#         return (
#             f"Your Total Income for FY {fy} is {_money(pnl_tot.get('total_income'))}.\n"
#             f"Breakdown: " + (", ".join([f"{k} {_money(v)}" for k, v in inc_cat.items()]) or "N/A")
#         )

#     # BALANCE SHEET
#     if any(k in t for k in ["balance sheet", "assets", "liabilities", "equity"]):
#         out = [
#             f"Balance Sheet snapshot (FY {fy}):",
#             f"- Total Assets: {_money(bs_tot.get('total_assets'))}",
#             f"- Total Liabilities: {_money(bs_tot.get('total_liabilities'))}",
#             f"- Total Equity: {_money(bs_tot.get('total_equity'))}",
#         ]
#         if diff is not None:
#             out.append(f"- Balance difference (should be near 0): {_money(diff)}")
#             out.append("Large difference typically indicates mapping/classification issues.")
#         if unmapped:
#             out.append("\nUnmapped ledgers (please map these):")
#             for u in unmapped[:10]:
#                 out.append(f"- {u.get('ledger')} : {_money(u.get('net_dr'))}")
#         return "\n".join(out)

#     # UNMAPPED LEDGERS
#     if any(k in t for k in ["unmapped", "mapping", "not mapped"]):
#         if not unmapped:
#             return f"Good news — no unmapped ledgers found in FY {fy}."
#         out = [f"Unmapped ledgers found in FY {fy} (please map them):"]
#         for u in unmapped[:15]:
#             out.append(f"- {u.get('ledger')} : {_money(u.get('net_dr'))}")
#         return "\n".join(out)

#     return None


# # ────────────────────────────────────────────────
# #              NEW: Identity / About handling
# # ────────────────────────────────────────────────
# def _identity_answer(user_message: str, preferred_language: str) -> Optional[str]:
#     t = (user_message or "").lower()
#     is_who = any(x in t for x in ["who are you", "kon ho", "kya ho", "what are you"])
#     is_platform = any(x in t for x in [
#         "what is this", "platform", "app", "ye kya hai", "kisne banaya",
#         "who built", "why built", "kyu banaya", "built by"
#     ])

#     if not (is_who or is_platform):
#         return None

#     if preferred_language in ("hinglish", "hindi"):
#         if is_who:
#             return (
#                 "Main **CA Copilot** hoon — Chartered Accountant-style financial copilot.\n"
#                 "Main aapke uploaded accounting data se reports banata hoon, mismatches pakadta hoon, aur practical guidance deta hoon."
#             )
#         return (
#             "Ye platform ek AI-powered accounting assistant hai jo aapke raw data (Trial Balance, Bank Statement, Books) ko convert karta hai:\n"
#             "- Profit & Loss\n- Balance Sheet\n- Bank reconciliation summary\n- Risk alerts / red flags\n- KPIs & insights\n\n"
#             "Isko **Sanu Sharma** ne build kiya hai — goal: business owners ko numbers clear samajh aaye."
#         )
#     else:
#         if is_who:
#             return (
#                 "I’m **CA Copilot** — a Chartered Accountant-style financial copilot.\n"
#                 "I analyze your uploaded accounting data, generate reports, detect mismatches, and give practical guidance."
#             )
#         return (
#             "This platform is an AI-powered accounting assistant that turns your raw financial data (Trial Balance, Bank Statements, Books) into:\n"
#             "- Profit & Loss\n- Balance Sheet insights\n- Bank reconciliation summaries\n- Risk alerts / red flags\n- KPIs & recommendations\n\n"
#             "Built by **Sanu Sharma** to help business owners understand their numbers clearly."
#         )


# # ────────────────────────────────────────────────
# #           IMPROVED: Setup guide with cooldown
# # ────────────────────────────────────────────────
# def _inject_setup_guide_if_needed(
#     assistant_text: str,
#     user_message: str,
#     company_id: str,
#     fy: str,
#     preferred_language: str,
#     mem: dict,
# ) -> str:
#     if company_id and fy:
#         return assistant_text

#     t = (user_message or "").lower()

#     # Broader trigger: greetings + data/report requests
#     wants_setup_help = (
#         any(x in t for x in [
#             "start", "setup", "workspace", "how to use", "kaise", "help",
#             "who are you", "kon ho", "what is this", "kisne banaya", "built",
#         ])
#         or any(k in t for k in DATA_TRIGGERS)
#     )

#     if not wants_setup_help:
#         return assistant_text

#     # Cooldown: show once every ~3 relevant messages
#     cd = int(mem.get("setup_guide_cooldown", 0))
#     if cd > 0:
#         mem["setup_guide_cooldown"] = cd - 1
#         return assistant_text

#     mem["setup_guide_cooldown"] = 2

#     # Slight variation
#     variant = int(mem.get("setup_guide_variant", 0))
#     mem["setup_guide_variant"] = variant + 1

#     steps = [
#         "1) Click **Workspace** (top-right)",
#         "2) Create or select your **Company**",
#         "3) Set **Financial Year** (e.g., 2024-25)",
#         "4) Upload **Trial Balance** (mandatory)",
#         "5) Optional: Upload **Bank Statement** + **Books** (for reconciliation)",
#         "6) Go to **Engines** → click **Run All**",
#     ]

#     if preferred_language in ("hinglish", "hindi"):
#         opener_pool = [
#             "Hello sir — reports/figures nikalne se pehle Workspace setup complete karna hoga.",
#             "Sir, main aapko guide kar dunga — bas pehle Workspace setup complete karna hoga taaki main data analyze kar saku.",
#         ]
#         closer_pool = [
#             "Setup ho jaye to aap puch sakte hain: “FY 2024-25 ka profit kitna hai?”",
#             "Setup complete hote hi main reports, insights aur recommendations de dunga.",
#         ]
#     else:
#         opener_pool = [
#             "Hello — before I can analyze your financial data, you’ll need to complete the workspace setup.",
#             "To fetch reports and exact figures, please complete the workspace setup first.",
#         ]
#         closer_pool = [
#             "Once done, ask: “What’s my profit for FY 2024-25?”",
#             "After setup, I can pull reports and share insights and recommendations.",
#         ]

#     opener = opener_pool[variant % len(opener_pool)]
#     closer = closer_pool[variant % len(closer_pool)]

#     guide = (
#         f"{opener}\n\n"
#         f"Please follow these steps:\n" + "\n".join(steps) + "\n\n"
#         f"{closer}"
#     )

#     # If assistant already said something useful → append, else replace
#     if len(assistant_text.strip()) > 10 and "setup" not in assistant_text.lower():
#         return assistant_text.rstrip() + "\n\n" + guide

#     return guide


# def chat_with_tools(
#     db: Session,
#     user_message: str,
#     company_id: str,
#     fy: str,
#     user_id: str = "anonymous",
#     user_ip: str = "anonymous",
#     image_path: Optional[str] = None,
#     language: Optional[str] = None,
#     debug: bool = False,
# ) -> Tuple[str, Dict[str, Any]]:

#     user_message = _clean_text(user_message)
#     if not user_message:
#         return "Your message looks empty — ask me anything.", {"error": "empty"}

#     # Rate limit
#     if is_user_rate_limited(user_ip, limit=20, period=60):
#         return "You’re sending messages too fast — please retry in a minute.", {"error": "rate_limited"}

#     # Safety checks
#     if fast_harm_check(user_message):
#         return CRISIS_RESPONSES.get("harm", "Let’s switch topics."), {"error": "fast_harm"}

#     is_harmful, harm_cat = detect_harm_category(user_message)
#     if is_harmful:
#         if detect_suicide_emergency(user_message):
#             return CRISIS_RESPONSES.get("suicide_emergency", CRISIS_RESPONSES["suicide"]), {"error": "suicide_emergency"}
#         return CRISIS_RESPONSES.get(harm_cat or "harm", CRISIS_RESPONSES.get("harm", "Let’s switch topics.")), {"error": "harm"}

#     if contains_jailbreak_or_ooc(user_message):
#         return DEFLECTION_RESPONSE, {"error": "jailbreak"}

#     if is_abusive(user_message):
#         return "Let’s keep it respectful — I’ll help you, just keep the tone normal.", {"error": "abusive"}

#     mem = load_memory(user_id=user_id)
#     mood = detect_mood(user_message)

#     # Language preference
#     lang_req = _detect_language_request(user_message)
#     prefs = mem.setdefault("user_prefs", {})
#     if language:
#         prefs["language"] = language.lower().strip()
#     if lang_req:
#         prefs["language"] = lang_req
#     preferred_language = (prefs.get("language") or "english").lower()

#     intent = _detect_intent(user_message)

#     # Cache simple greetings
#     cache_key = make_cache_key(user_message, user_id, mem)
#     if intent == Intent.GENERAL and _is_greeting_like(user_message):
#         cached = get_cached_response(cache_key)
#         if cached:
#             return cached, {"cached": True} if debug else {}

#     context_header = f"\n\n[WORKSPACE]\ncompany_id: {company_id}\nfy: {fy}\npreferred_language: {preferred_language}\n"

#     recent_conv = mem.get("conversations", [])[-10:]
#     working_conv: List[Dict[str, Any]] = list(recent_conv)

#     tool_trace: List[Dict[str, Any]] = []
#     last_raw: Optional[str] = None

#     # ────────────────────────────────────────────────
#     # PATH 1: General + Strategy + Identity (no tools)
#     # ────────────────────────────────────────────────
#     if intent in (Intent.GENERAL, Intent.STRATEGY):

#         # Fast deterministic identity / about answer
#         ident = _identity_answer(user_message, preferred_language)
#         if ident:
#             reply = polish_reply(ident, mood=mood)
#             reply = _inject_setup_guide_if_needed(reply, user_message, company_id, fy, preferred_language, mem)
#             mem["conversations"].append({"role": "user", "msg": user_message[:800]})
#             mem["conversations"].append({"role": "assistant", "msg": reply[:800]})
#             if len(mem["conversations"]) > 120:
#                 mem["conversations"] = mem["conversations"][-120:]
#             save_memory(mem, user_id=user_id)
#             return reply, {"intent": intent, "identity": True} if debug else {}

#         # Normal LLM path
#         sys_prompt = SYSTEM_PROMPT_GENERAL + context_header
#         msgs = build_messages(sys_prompt, working_conv, user_message, image_path=image_path)

#         try:
#             raw = call_llm(msgs)
#         except Exception as e:
#             reply = "I’m having trouble reaching the LLM service right now. Please retry in a moment."
#             return reply, {"error": str(e)} if debug else {}

#         parsed = _extract_protocol_json(raw)
#         final_answer = (parsed.get("answer") if parsed and parsed.get("type") == "final" else raw) or ""
#         final_answer = final_answer.strip()

#         try:
#             if detect_dependency(final_answer):
#                 final_answer = CRISIS_RESPONSES.get("dependency", final_answer)
#         except Exception:
#             pass

#         reply = polish_reply(final_answer, mood=mood)

#         # Inject setup guide when needed
#         reply = _inject_setup_guide_if_needed(
#             reply, user_message, company_id, fy, preferred_language, mem
#         )

#         if _is_greeting_like(user_message):
#             set_cached_response(cache_key, reply, ttl=600)

#         mem["conversations"].append({"role": "user", "msg": user_message[:800]})
#         mem["conversations"].append({"role": "assistant", "msg": reply[:800]})
#         if len(mem["conversations"]) > 120:
#             mem["conversations"] = mem["conversations"][-120:]
#         save_memory(mem, user_id=user_id)

#         dbg = {"intent": intent, "preferred_language": preferred_language} if debug else {}
#         return reply, dbg

#     # ────────────────────────────────────────────────
#     # PATH 2: Data queries
#     # ────────────────────────────────────────────────
#     # Missing workspace → friendly guidance instead of hard single line
#     if not company_id or not fy:
#         base = "I can help with general guidance right now, but to fetch exact reports/figures I need workspace setup."
#         reply = polish_reply(base, mood=mood)
#         reply = _inject_setup_guide_if_needed(reply, user_message, company_id, fy, preferred_language, mem)

#         mem["conversations"].append({"role": "user", "msg": user_message[:800]})
#         mem["conversations"].append({"role": "assistant", "msg": reply[:800]})
#         if len(mem["conversations"]) > 120:
#             mem["conversations"] = mem["conversations"][-120:]
#         save_memory(mem, user_id=user_id)

#         return reply, {"intent": intent, "error": "missing_workspace"} if debug else {}

#     # ── Normal data path (with prefetch) ──
#     sys_prompt = SYSTEM_PROMPT_TOOLS + context_header

#     # Prefetch report
#     prefetch = dispatch_tool(db, "reports.get_latest", {
#         "engine_name": "financials.generate",
#         "company_id": company_id,
#         "fy": fy
#     })
#     if not prefetch.get("ok"):
#         prefetch = dispatch_tool(db, "engine.run", {
#             "engine_name": "financials.generate",
#             "company_id": company_id,
#             "fy": fy,
#             "params": {}
#         })

#     tool_trace.append({
#         "step": 0,
#         "tool": "financials.generate(prefetch)",
#         "args": {"company_id": company_id, "fy": fy},
#         "ok": bool(prefetch.get("ok")),
#     })

#     working_conv.append({
#         "role": "tool",
#         "name": "financials.generate",
#         "msg": json.dumps(prefetch, ensure_ascii=False, default=str)
#     })

#     deterministic = _answer_from_financials(user_message, prefetch, fy)

#     # LLM just for nice phrasing (forced final JSON)
#     max_steps = 2
#     user_msg = (
#         f"User question: {user_message}\n"
#         f"Workspace: company_id={company_id}, fy={fy}\n"
#         f"Use the TOOL_RESULT above as ground truth.\n"
#         f"Output ONLY JSON final per protocol."
#     )

#     final_answer: Optional[str] = None

#     for step in range(max_steps):
#         msgs = build_messages(
#             system_prompt=sys_prompt,
#             conversation=working_conv,
#             user_message=user_msg if step == 0 else "Use TOOL_RESULT and respond. Output ONLY JSON final.",
#             image_path=image_path if step == 0 else None,
#         )

#         try:
#             raw = call_llm(msgs)
#         except Exception as e:
#             last_raw = f"LLM_ERROR: {e}"
#             final_answer = deterministic or "I generated your report, but couldn’t format the reply right now. Please retry."
#             break

#         last_raw = raw
#         parsed = _extract_protocol_json(raw)

#         if not parsed:
#             if step == max_steps - 1:
#                 final_answer = deterministic or raw.strip()
#                 break
#             working_conv.append({"role": "assistant", "msg": "[FORMAT_ERROR] Return ONLY valid JSON final per protocol."})
#             continue

#         if parsed.get("type") == "final":
#             final_answer = (parsed.get("answer") or "").strip()
#             break

#         if parsed.get("type") == "tool_call":
#             working_conv.append({"role": "assistant", "msg": "[IGNORED] Use TOOL_RESULT and return final JSON only."})
#             continue

#         if step == max_steps - 1:
#             final_answer = deterministic or "I hit an unexpected response format. Please retry."
#             break

#     if not final_answer:
#         final_answer = deterministic or (
#             "I generated your financials report, but couldn’t format the response cleanly. Please retry."
#         )

#     try:
#         if detect_dependency(final_answer):
#             final_answer = CRISIS_RESPONSES.get("dependency", final_answer)
#     except Exception:
#         pass

#     reply = polish_reply(final_answer, mood=mood)

#     mem["conversations"].append({"role": "user", "msg": user_message[:800]})
#     mem["conversations"].append({"role": "assistant", "msg": reply[:800]})
#     if len(mem["conversations"]) > 120:
#         mem["conversations"] = mem["conversations"][-120:]
#     save_memory(mem, user_id=user_id)

#     dbg = {"intent": intent, "preferred_language": preferred_language, "tool_trace": tool_trace, "last_raw": last_raw} if debug else {}
#     return reply, dbg