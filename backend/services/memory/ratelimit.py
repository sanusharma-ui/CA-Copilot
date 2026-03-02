from __future__ import annotations
from backend.services.memory.redis_conn import redis_client

def is_user_rate_limited(user_ip: str, limit: int = 20, period: int = 60) -> bool:
    r = redis_client()
    if not r:
        return False
    key = f"ratelimit:{user_ip}"
    try:
        current = r.incr(key)
        if current == 1:
            r.expire(key, period)
        return current > limit
    except Exception:
        return False
