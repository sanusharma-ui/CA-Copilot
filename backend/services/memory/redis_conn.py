from __future__ import annotations
import os
import json
import logging
from typing import Optional
import redis

from backend.config import settings

logger = logging.getLogger(__name__)

r: Optional[redis.Redis] = None
REDIS_AVAILABLE = False

def init_redis() -> None:
    global r, REDIS_AVAILABLE
    if REDIS_AVAILABLE:
        return

    redis_url = settings.REDIS_URL or os.getenv("REDIS_URL")
    if not redis_url:
        r = None
        REDIS_AVAILABLE = False
        return

    try:
        r = redis.from_url(
            redis_url,
            socket_connect_timeout=5,
            socket_timeout=5,
            socket_keepalive=True,
            health_check_interval=30,
            retry_on_timeout=True,
            decode_responses=True,
            ssl_cert_reqs=None,
        )
        r.ping()
        REDIS_AVAILABLE = True
        logger.info("Redis connection established. Memory+cache enabled.")
    except Exception as e:
        logger.warning("Redis connection failed (%s). Falling back to file memory.", e)
        r = None
        REDIS_AVAILABLE = False

def redis_client() -> Optional[redis.Redis]:
    if not REDIS_AVAILABLE:
        init_redis()
    return r
