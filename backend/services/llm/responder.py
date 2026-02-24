from __future__ import annotations
import base64
import io
import logging
import os
import random
import time
from typing import Any, Dict, List, Optional

from PIL import Image
from tenacity import retry, stop_after_attempt, wait_exponential, wait_fixed, wait_chain, retry_if_exception_type

from backend.config import settings
from backend.services.llm.groq_client import get_groq_client, MODEL_PRIORITY

logger = logging.getLogger(__name__)

MAX_IMAGE_SIZE = (1024, 1024)

def encode_image_to_base64(image_path: str) -> Optional[str]:
    try:
        with Image.open(image_path) as img:
            if img.size[0] > MAX_IMAGE_SIZE[0] or img.size[1] > MAX_IMAGE_SIZE[1]:
                img.thumbnail(MAX_IMAGE_SIZE, Image.Resampling.LANCZOS)
            if img.mode != "RGB":
                img = img.convert("RGB")
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=85)
            return base64.b64encode(buf.getvalue()).decode("utf-8")
    except Exception as e:
        logger.error("Failed to encode image: %s", e)
        return None

@retry(
    stop=stop_after_attempt(3),
    wait=wait_chain(wait_fixed(2), wait_exponential(multiplier=1, min=4, max=10)),
    retry=retry_if_exception_type(Exception),
)
def safe_groq_call(messages: List[Dict[str, Any]], model: str) -> str:
    client = get_groq_client()
    completion = client.chat.completions.create(
        model=model,
        messages=messages,
        temperature=settings.LLM_TEMPERATURE,
        max_tokens=settings.LLM_MAX_TOKENS,
        top_p=settings.LLM_TOP_P,
    )
    # Groq SDKs / versions may return either an object with attributes or a dict.
    # Be resilient so we don't incorrectly treat valid responses as "empty".
    msg = completion.choices[0].message

    def _get(obj: Any, key: str) -> Any:
        if isinstance(obj, dict):
            return obj.get(key)
        return getattr(obj, key, None)

    content = _get(msg, "content")
    if content is not None:
        txt = str(content).strip()
        if txt:
            return txt

    tool_calls = _get(msg, "tool_calls")
    if tool_calls:
        # We are using JSON tool protocol, so tool_calls aren't expected
        return '{"type":"final","answer":"Tool call detected but not supported in this mode."}'

    # Extra fallbacks for edge cases
    finish_reason = None
    try:
        choice0 = completion.choices[0]
        finish_reason = getattr(choice0, "finish_reason", None) if not isinstance(choice0, dict) else choice0.get("finish_reason")
        if isinstance(msg, dict) and msg.get("content"):
            return str(msg.get("content")).strip()
    except Exception:
        pass

    logger.error(
        "Groq returned empty message. model=%s finish_reason=%s msg_type=%s msg=%r",
        model,
        finish_reason,
        type(msg),
        msg,
    )
    raise ValueError("Empty response from model")

def call_llm(messages: List[Dict[str, Any]]) -> str:
    # Optional micro-sleep in high traffic mode
    if os.getenv("HIGH_TRAFFIC", str(settings.HIGH_TRAFFIC).lower()) == "true":
        time.sleep(0.1)

    last_err = None
    for model in MODEL_PRIORITY:
        try:
            return safe_groq_call(messages, model)
        except Exception as e:
            last_err = e
            logger.error("Error with model %s: %s", model, e)
            if "429" in str(e):
                time.sleep(10 + random.uniform(0, 2))
            continue
    raise RuntimeError(f"All models failed. Last error: {last_err}")

def build_messages(
    system_prompt: str,
    conversation: List[Dict[str, Any]],
    user_message: str,
    image_path: Optional[str] = None,
) -> List[Dict[str, Any]]:
    messages: List[Dict[str, Any]] = [{"role": "system", "content": system_prompt}]
    for item in conversation:
        role = "user" if item.get("role") == "user" else "assistant"
        messages.append({"role": role, "content": item.get("msg", "")})

    if image_path and os.path.exists(image_path):
        b64 = encode_image_to_base64(image_path)
        if b64:
            messages.append({
                "role": "user",
                "content": [
                    {"type": "text", "text": user_message or "Please analyze."},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}
                ]
            })
        else:
            messages.append({"role": "user", "content": user_message})
    else:
        messages.append({"role": "user", "content": user_message})

    return messages