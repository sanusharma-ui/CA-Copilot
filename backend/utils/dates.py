from datetime import date, timedelta

def days_between(a: date, b: date) -> int:
    return abs((a - b).days)

def within_days(a: date, b: date, n: int) -> bool:
    return days_between(a, b) <= n

def clamp_int(x: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, x))
