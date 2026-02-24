import re
from typing import Optional, Tuple

def parse_fy_label(fy: str) -> Optional[Tuple[int, int]]:
    '''
    Accepts formats like:
      - '2024-25'
      - '2024-2025'
      - 'FY2024-25'
    Returns (start_year, end_year)
    '''
    if not fy:
        return None
    s = fy.strip().upper().replace("FY", "").strip()
    m = re.search(r"(20\d{2})\s*[-/]\s*(20\d{2}|\d{2})", s)
    if not m:
        return None
    start = int(m.group(1))
    end_raw = m.group(2)
    end = int(end_raw) if len(end_raw) == 4 else int(str(start)[:2] + end_raw)
    return start, end

def prev_fy_label(fy: str) -> Optional[str]:
    parsed = parse_fy_label(fy)
    if not parsed:
        return None
    start, end = parsed
    return f"{start-1}-{str(end-1)[-2:]}"
