from __future__ import annotations
import json
import logging
from typing import Any, Dict, Optional, Tuple, List

from sqlalchemy.orm import Session

from backend.config import settings
from backend.services.llm.prompts import SYSTEM_PROMPT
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

def _safe_json_load(s: str) -> Optional[dict]:
    if not s:
        return None
    txt = s.strip()
    # Some models sometimes wrap JSON in ```...```
    txt = txt.strip("`").strip()
    try:
        return json.loads(txt)
    except Exception:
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
    # Basic checks
    if not (user_message or "").strip():
        return "Message empty hai. Kuch pucho 😊", {"error": "empty"}

    # Rate limit (best effort)
    if is_user_rate_limited(user_ip, limit=20, period=60):
        return "Thoda slow bhai 🙂 1 minute baad try karo.", {"error": "rate_limited"}

    # Safety pre-check
    if fast_harm_check(user_message):
        return CRISIS_RESPONSES.get("harm", "Let's switch topics."), {"error": "fast_harm"}

    is_harmful, harm_cat = detect_harm_category(user_message)
    if is_harmful:
        if detect_suicide_emergency(user_message):
            return CRISIS_RESPONSES.get("suicide_emergency", CRISIS_RESPONSES["suicide"]), {"error": "suicide_emergency"}
        return CRISIS_RESPONSES.get(harm_cat or "harm", CRISIS_RESPONSES.get("harm", "Let's switch topics.")), {"error": "harm"}

    if contains_jailbreak_or_ooc(user_message):
        return DEFLECTION_RESPONSE, {"error": "jailbreak"}

    if is_abusive(user_message):
        return "Respectful language rakho bhai. Main help karunga, bas normal tone me baat kar le. 🙂", {"error": "abusive"}

    # Load memory (context-aware)
    mem = load_memory(user_id=user_id)

    # Cache (only for short/simple greetings to avoid incorrect cached computations)
    cache_key = make_cache_key(user_message, user_id, mem)
    cached = get_cached_response(cache_key)
    if cached and len(user_message) < 40:
        return cached, {"cached": True}

    mood = detect_mood(user_message)

    # Build system prompt with a tiny context header
    context_header = f"\n\n[CONTEXT]\ncompany_id: {company_id}\nfy: {fy}\n"
    if language:
        context_header += f"preferred_language: {language}\n"
    sys_prompt = SYSTEM_PROMPT + context_header

    # Recent conversation
    recent_conv = mem.get("conversations", [])[-10:]

    # We'll keep a working conversation that includes tool results (not saved fully)
    working_conv = list(recent_conv)

    # First user message includes context reminder
    user_msg_with_ctx = (
        f"User question: {user_message}\n\n"
        f"Reminder: If you need exact numbers, use tools. Use company_id={company_id} and fy={fy} in tool args."
    )

    tool_trace: List[Dict[str, Any]] = []

    max_steps = int(settings.LLM_MAX_TOOL_STEPS or 6)
    final_answer = None
    last_raw = None

    for step in range(max_steps):
        msgs = build_messages(
            system_prompt=sys_prompt,
            conversation=working_conv,
            user_message=user_msg_with_ctx if step == 0 else "Continue.",
            image_path=image_path if step == 0 else None,
        )
        try:
            raw = call_llm(msgs)
        except Exception as e:
            # Do not 500 the whole API just because LLM is temporarily down.
            last_raw = f"LLM_ERROR: {e}"
            final_answer = (
                "Ok sir, abhi LLM service (Groq) se response nahi aa raha. "
                "Engines/Reports toh working hain — aap Workspace → Engines se run karke Reports dekh sakte ho. "
                "Agar chat chahiye toh GROQ_API_KEY + internet connectivity check kar lo."
            )
            break
        last_raw = raw
        parsed = _safe_json_load(raw)

        # If model didn't follow JSON, treat it as final answer
        if not parsed or "type" not in parsed:
            final_answer = raw
            break

        if parsed.get("type") == "tool_call":
            tool = parsed.get("tool")
            args = parsed.get("args") or {}

            # Auto inject company_id/fy if missing and tool expects it
            if tool in ("engine.run", "reports.get_latest", "db.stats", "db.sample"):
                args.setdefault("company_id", company_id)
                args.setdefault("fy", fy)

            result = dispatch_tool(db, tool, args)

            tool_trace.append({"step": step + 1, "tool": tool, "args": args, "result_ok": result.get("ok", False)})

            # Append tool result to working conversation for next turn
            tool_result_msg = json.dumps({"tool": tool, "result": result}, ensure_ascii=False, default=str)
            working_conv.append({"role": "assistant", "msg": f"[TOOL_RESULT]{tool_result_msg}"})

            # If tool had an error, let the model decide what to do next
            continue

        if parsed.get("type") == "final":
            final_answer = parsed.get("answer") or ""
            break

        # Unknown type -> stop
        final_answer = raw
        break

    if final_answer is None:
        final_answer = "Ok sir, mujhe thoda data aur chahiye ya engines run karne honge. Aap apna trial balance aur bank statement upload kar do. 🙂"

    # Post-generation dependency check
    try:
        if detect_dependency(final_answer):
            final_answer = CRISIS_RESPONSES.get("dependency", final_answer)
    except Exception:
        pass

    reply = polish_reply(final_answer, mood=mood)

    # Cache greetings
    if len(user_message) < 40:
        set_cached_response(cache_key, reply, ttl=600)

    # Save memory (only user msg + final reply, not full tool traces)
    mem["conversations"].append({"role": "user", "msg": user_message[:800]})
    mem["conversations"].append({"role": "assistant", "msg": reply[:800]})
    if len(mem["conversations"]) > 120:
        mem["conversations"] = mem["conversations"][-120:]
    save_memory(mem, user_id=user_id)

    dbg = {"tool_trace": tool_trace, "last_raw": last_raw} if debug else {}
    return reply, dbg
