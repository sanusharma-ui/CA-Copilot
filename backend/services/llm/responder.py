# backend/services/llm/responder.py
from __future__ import annotations

import base64
import io
import logging
import os
import random
import time
from typing import Any, Dict, List, Optional

from tenacity import retry, stop_after_attempt, wait_chain, wait_exponential, wait_fixed, retry_if_exception_type

from backend.config import settings
from backend.services.llm.groq_client import get_groq_client, MODEL_PRIORITY

logger = logging.getLogger(__name__)

MAX_IMAGE_SIZE = (1024, 1024)


def encode_image_to_base64(image_path: str) -> Optional[str]:
    """Pillow optional. Returns base64 JPEG or None on failure."""
    if not os.path.isfile(image_path):
        logger.warning("Image file not found: %s", image_path)
        return None

    try:
        from PIL import Image
    except ImportError:
        logger.warning("Pillow not installed. Image input ignored.")
        return None

    try:
        with Image.open(image_path) as img:
            if img.size[0] > MAX_IMAGE_SIZE[0] or img.size[1] > MAX_IMAGE_SIZE[1]:
                img.thumbnail(MAX_IMAGE_SIZE, Image.Resampling.LANCZOS)
            if img.mode != "RGB":
                img = img.convert("RGB")
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=85, optimize=True)
            return base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception as e:
        logger.error("Failed to encode image %s: %s", image_path, e)
        return None


@retry(
    stop=stop_after_attempt(3),
    wait=wait_chain(wait_fixed(2), wait_exponential(multiplier=1, min=4, max=10)),
    retry=retry_if_exception_type(Exception),
    reraise=True,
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

    choice = completion.choices[0]

    # Handle both object and dict-style responses
    if hasattr(choice, "message"):
        content = choice.message.content
    else:
        content = choice.get("message", {}).get("content")

    if content and isinstance(content, str):
        cleaned = content.strip()
        if cleaned:
            return cleaned

    finish_reason = getattr(choice, "finish_reason", None) or choice.get("finish_reason")
    logger.error(
        "Groq returned empty/invalid content. model=%s finish_reason=%s choice=%r",
        model, finish_reason, choice
    )
    raise ValueError(f"Empty or invalid response from model (finish_reason={finish_reason})")


def call_llm(messages: List[Dict[str, Any]]) -> str:
    if os.getenv("HIGH_TRAFFIC", str(getattr(settings, "HIGH_TRAFFIC", False)).lower()) == "true":
        time.sleep(0.1 + random.uniform(0, 0.05))  # tiny jitter

    last_err = None
    for model in MODEL_PRIORITY:
        try:
            return safe_groq_call(messages, model)
        except Exception as e:
            last_err = e
            logger.error("Model %s failed: %s", model, str(e)[:180])
            if "429" in str(e) or "rate limit" in str(e).lower():
                time.sleep(10 + random.uniform(0, 4))
            continue

    msg = f"All models failed ({len(MODEL_PRIORITY)} attempts). Last error: {last_err}"
    logger.error(msg)
    raise RuntimeError(msg)


def build_messages(
    system_prompt: str,
    conversation: List[Dict[str, Any]],
    user_message: str,
    image_path: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """
    Build Groq-compatible message list.
    Tool results are injected as assistant messages with [TOOL_RESULT] prefix
    (Groq does not currently support role="tool" natively like OpenAI).
    """
    messages: List[Dict[str, Any]] = [{"role": "system", "content": system_prompt}]

    for item in conversation:
        role = item.get("role")
        content = item.get("msg", "").strip()

        if role == "tool":
            tool_name = item.get("name", "tool")
            # Inject tool result as assistant message (Groq-friendly)
            messages.append({
                "role": "assistant",
                "content": f"[TOOL_RESULT name={tool_name}] {content}"
            })
        else:
            messages.append({
                "role": "user" if role == "user" else "assistant",
                "content": content,
            })

    # Final user message (with optional image)
    if image_path and os.path.exists(image_path):
        b64 = encode_image_to_base64(image_path)
        if b64:
            messages.append({
                "role": "user",
                "content": [
                    {"type": "text", "text": user_message or "Please analyze this image."},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}
                ]
            })
        else:
            messages.append({"role": "user", "content": user_message})
    else:
        messages.append({"role": "user", "content": user_message})

    return messages