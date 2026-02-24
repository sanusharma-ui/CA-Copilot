from __future__ import annotations
import os
from dotenv import load_dotenv

from backend.config import settings

load_dotenv()

try:
    from groq import Groq  # type: ignore
except Exception:  # pragma: no cover
    Groq = None  # type: ignore

def get_groq_client():
    if Groq is None:
        raise ImportError("groq package not installed. Run: pip install groq")
    api_key = settings.GROQ_API_KEY or os.getenv("GROQ_API_KEY")
    if not api_key:
        raise ValueError("GROQ_API_KEY not found. Put it in .env")
    return Groq(api_key=api_key)

MODEL_PRIORITY = [
    "llama-3.3-70b-versatile",
    "meta-llama/llama-4-maverick-17b-128e-instruct",
    "meta-llama/llama-4-scout-17b-16e-instruct",
    "qwen/qwen3-32b",
    "llama-3.1-8b-instant",
]
