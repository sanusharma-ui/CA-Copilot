from __future__ import annotations
import os
import json
import logging
from typing import Dict, Any, Optional

from backend.services.memory.redis_conn import redis_client, init_redis
from backend.config import settings

logger = logging.getLogger(__name__)

def _safe_user_id(user_id: str) -> str:
    uid = (user_id or "anonymous").strip()
    if not uid:
        uid = "anonymous"
    uid = "".join(c for c in uid if c.isalnum() or c in ("-", "_"))[:80]
    return uid or "anonymous"

def _redis_mem_key(user_id: str) -> str:
    return f"mem:{_safe_user_id(user_id)}"

def get_memory_path(user_id: str = "anonymous") -> str:
    memory_dir = os.path.join(os.path.dirname(__file__), "memory")
    os.makedirs(memory_dir, exist_ok=True)
    uid = _safe_user_id(user_id)
    return os.path.join(memory_dir, f"{uid}.json")

def ensure_memory(user_id: str = "anonymous") -> None:
    init_redis()
    r = redis_client()
    if r:
        key = _redis_mem_key(user_id)
        try:
            if not r.get(key):
                initial = {"user": {"name": None, "notes": {}}, "conversations": []}
                r.set(key, json.dumps(initial))
            return
        except Exception as e:
            logger.warning("Redis ensure memory failed: %s. Falling back to file.", e)

    path = get_memory_path(user_id)
    if not os.path.exists(path):
        initial = {"user": {"name": None, "notes": {}}, "conversations": []}
        with open(path, "w", encoding="utf-8") as f:
            json.dump(initial, f, indent=2, ensure_ascii=False)

def load_memory(user_id: str = "anonymous") -> Dict[str, Any]:
    ensure_memory(user_id)
    r = redis_client()
    if r:
        key = _redis_mem_key(user_id)
        try:
            raw = r.get(key)
            if raw:
                return json.loads(raw)
        except Exception as e:
            logger.warning("Redis load memory failed: %s. Falling back to file.", e)

    with open(get_memory_path(user_id), "r", encoding="utf-8") as f:
        return json.load(f)

def save_memory(data: Dict[str, Any], user_id: str = "anonymous") -> None:
    r = redis_client()
    if r:
        key = _redis_mem_key(user_id)
        try:
            r.set(key, json.dumps(data, ensure_ascii=False))
            return
        except Exception as e:
            logger.warning("Redis save memory failed: %s. Falling back to file.", e)

    with open(get_memory_path(user_id), "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
