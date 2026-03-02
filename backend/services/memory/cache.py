from __future__ import annotations
import hashlib
from typing import Optional, Dict, Any
from backend.services.memory.redis_conn import redis_client

def _redis_cache_key(cache_key: str) -> str:
    return f"cache:{cache_key}"

def _context_signature(mem: Dict[str, Any]) -> str:
    tail = mem.get("conversations", [])[-4:]
    return "|".join([f"{x.get('role')}:{(x.get('msg') or '')[:60]}" for x in tail])

def make_cache_key(user_message: str, user_id: str, mem: Dict[str, Any]) -> str:
    raw = f"{user_id}:{_context_signature(mem)}:{user_message}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()

def get_cached_response(cache_key: str) -> Optional[str]:
    r = redis_client()
    if r:
        try:
            return r.get(_redis_cache_key(cache_key))
        except Exception:
            return None
    return None

def set_cached_response(cache_key: str, response: str, ttl: int = 600) -> None:
    r = redis_client()
    if r:
        try:
            r.setex(_redis_cache_key(cache_key), ttl, response)
        except Exception:
            pass
