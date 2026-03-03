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

# Groq JSON mode ("json_object") is the most compatible way to force valid JSON output.
# We still keep a fallback path for models that don't support it.
_DEFAULT_JSON_MODE = {"type": "json_object"}


def encode_image_to_base64(image_path: str) -> Optional[str]:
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
def safe_groq_call(messages: List[Dict[str, Any]], model: str, force_json: bool = True) -> str:
    """
    Single model call with retries.

    We prefer JSON mode to reduce parsing/format errors.
    If the model rejects JSON mode, we fall back to normal generation for that model.
    """
    client = get_groq_client()

    kwargs: Dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": settings.LLM_TEMPERATURE,
        "max_tokens": settings.LLM_MAX_TOKENS,
        "top_p": settings.LLM_TOP_P,
    }

    if force_json:
        # JSON mode (valid JSON object) — best effort compatibility.
        kwargs["response_format"] = _DEFAULT_JSON_MODE

    try:
        completion = client.chat.completions.create(**kwargs)
    except Exception as e:
        # Fallback: some models/providers reject response_format.
        msg = str(e).lower()
        if force_json and ("response_format" in msg or "json_object" in msg or "json mode" in msg):
            kwargs.pop("response_format", None)
            completion = client.chat.completions.create(**kwargs)
        else:
            raise

    choice = completion.choices[0]
    content = getattr(choice, "message", None).content if hasattr(choice, "message") else choice.get("message", {}).get("content")

    if content and isinstance(content, str):
        cleaned = content.strip()
        if cleaned:
            return cleaned

    finish_reason = getattr(choice, "finish_reason", None) or choice.get("finish_reason")
    logger.error("Groq returned empty/invalid content. model=%s finish_reason=%s choice=%r", model, finish_reason, choice)
    raise ValueError(f"Empty or invalid response from model (finish_reason={finish_reason})")


def call_llm(messages: List[Dict[str, Any]]) -> str:
    """
    Tries multiple models in priority order.

    Uses a mild jitter when HIGH_TRAFFIC is enabled to avoid thundering herds.
    """
    if os.getenv("HIGH_TRAFFIC", str(getattr(settings, "HIGH_TRAFFIC", False)).lower()) == "true":
        time.sleep(0.1 + random.uniform(0, 0.05))

    last_err: Optional[Exception] = None
    for model in MODEL_PRIORITY:
        try:
            return safe_groq_call(messages, model, force_json=True)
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
    Groq Chat Completions uses OpenAI-style messages; however some models/providers
    do not support role="tool" consistently. We therefore inject tool results
    as assistant messages using a strict prefix:

        [TOOL_RESULT name=<tool_name>] { ...json... }

    The system prompt instructs the model to treat TOOL_RESULT as ground truth.
    """
    messages: List[Dict[str, Any]] = [{"role": "system", "content": system_prompt}]

    for item in conversation:
        role = item.get("role")
        content = (item.get("msg") or "").strip()

        if role == "tool":
            tool_name = item.get("name", "tool")
            messages.append({
                "role": "assistant",
                "content": f"[TOOL_RESULT name={tool_name}] {content}"
            })
        else:
            messages.append({
                "role": "user" if role == "user" else "assistant",
                "content": content,
            })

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
