from fastapi import Header

def get_user_id(x_user_id: str | None = Header(default=None)) -> str:
    return (x_user_id or "anonymous").strip() or "anonymous"

def get_user_ip(x_forwarded_for: str | None = Header(default=None)) -> str:
    # best-effort. if behind a proxy, x-forwarded-for may contain a list
    ip = (x_forwarded_for or "anonymous").split(",")[0].strip()
    return ip or "anonymous"
