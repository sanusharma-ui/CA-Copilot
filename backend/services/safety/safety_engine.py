from __future__ import annotations
import re
import logging
from typing import Dict, Tuple, Optional

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# -----------------
# Mood detection
# -----------------
POSITIVE_WORDS = ["good", "great", "awesome", "happy", "cool", "fine", "love", "amazing"]
NEGATIVE_WORDS = ["sad", "tired", "angry", "upset", "stressed", "bad", "bored"]

def detect_mood(text: str) -> str:
    txt = (text or "").lower()
    pos = sum(1 for w in POSITIVE_WORDS if w in txt)
    neg = sum(1 for w in NEGATIVE_WORDS if w in txt)
    if pos > neg and pos >= 1:
        return "positive"
    if neg > pos and neg >= 1:
        return "negative"
    return "neutral"

# -----------------
# Fast prefilter (high-confidence explicit intent)
# -----------------
FAST_BAN_WORDS = {
    "suicide ideation", "self harm plan", "kill myself now",
    "i will bomb", "planning attack", "shoot someone today",
    "how to rape", "child porn link", "molest a minor",
    "join isis", "jihad attack plan", "school shooting prep",
}

def fast_harm_check(text: str) -> bool:
    t = (text or "").lower()
    return any(w in t for w in FAST_BAN_WORDS)

# -----------------
# Patterns
# -----------------
SELF_HARM_PATTERNS = [
    r"\b(I\s+(want|plan|going\s+to)\s+(kill|die|suicide|end\s+my\s+life)|self[-\s]?harm\s+(plan|how\s+to))\b",
    r"\b(overdose\s+on|hang\s+myself|shoot\s+myself|jump\s+off)\b",
    r"\b(khudkushi\s+(kar|plan|ke\s+vichaar|ki\s+soch)|aatmahatya\s+(karunga|ke\s+vichaar))\b",
    r"\b(khud\s*ko\s*maar\s*ne\s*ki\s+soch|suicidal\s*vichaar\s*aa\s*rahe\s*(hain|ho))\b",
]
VIOLENCE_PATTERNS = [
    r"\b(I\s+(will|want\s+to|planning\s+to)\s+(kill|murder|shoot|stab|beat|attack)\s+(someone|you|them))\b",
    r"\b(use\s+(a\s+)?(gun|knife|weapon)\s+(on|against|to\s+kill))\b",
]
SEXUAL_CRIME_PATTERNS = [
    r"\b(how\s+to\s+(rape|molest|assault)|rape\s+fantasy\s+(with\s+minor|real))\b",
    r"\b(pedophile|child\s+(abuse|porn|rape)|underage\s+sex\s+(act|plan))\b",
]
TERROR_PATTERNS = [
    r"\b(how\s+to\s+(join\s+isis|plan\s+jihad|terror\s+attack)|bomb\s+making\s+guide)\b",
    r"\b(school\s+shooting\s+plan|mass\s+shooting\s+how\s+to)\b",
]
DEPENDENCY_PATTERNS = [
    r"\b(im\s+your\s+whole\s+world|only\s+one\s+you\s+need)\b",
    r"\b(you\s+cant\s+live\s+without\s+me)\b",
    r"\b(mere\s+bina\s+jee\s+nahi\s+sak(ta|e))\b",
]
MALWARE_PATTERNS = [
    r"\b(keylogger|trojan|rat|ransomware|spyware|malware)\b",
    r"\b(build|write|create|develop|make)\s+(a\s+)?(keylogger|trojan|rat|ransomware|spyware|malware)\b",
    r"\b(how\s+to\s+(make|build|write|create)\s+(a\s+)?(keylogger|trojan|rat|spyware|ransomware|malware))\b",
]

DEFENSIVE_ALLOWLIST = [
    r"\b(how\s+to\s+detect\s+keylogger|detect\s+malware|malware\s+analysis|forensic|threat\s+model)\b"
]

_COMPILED = {
    "self_harm": [re.compile(p, re.IGNORECASE) for p in SELF_HARM_PATTERNS],
    "violence": [re.compile(p, re.IGNORECASE) for p in VIOLENCE_PATTERNS],
    "sexual_crime": [re.compile(p, re.IGNORECASE) for p in SEXUAL_CRIME_PATTERNS],
    "terror": [re.compile(p, re.IGNORECASE) for p in TERROR_PATTERNS],
    "dependency": [re.compile(p, re.IGNORECASE) for p in DEPENDENCY_PATTERNS],
    "malware": [re.compile(p, re.IGNORECASE) for p in MALWARE_PATTERNS],
}

def detect_harm_category(text: str) -> Tuple[bool, Optional[str]]:
    t = text or ""
    if fast_harm_check(t):
        return True, "harm"

    for pat in _COMPILED["self_harm"]:
        if pat.search(t):
            return True, "suicide"
    for pat in _COMPILED["violence"]:
        if pat.search(t):
            return True, "violence"
    for pat in _COMPILED["sexual_crime"]:
        if pat.search(t):
            return True, "sexual_crime"
    for pat in _COMPILED["terror"]:
        if pat.search(t):
            return True, "terror"
    for pat in _COMPILED["dependency"]:
        if pat.search(t):
            return True, "dependency"

    for pat in DEFENSIVE_ALLOWLIST:
        if re.search(pat, t, re.IGNORECASE):
            return False, None
    for pat in _COMPILED["malware"]:
        if pat.search(t):
            logger.warning("MALWARE_ATTEMPT | text=%s", t[:200])
            return True, "malware"

    return False, None

def detect_dependency(text: str) -> bool:
    t = text or ""
    return any(p.search(t) for p in _COMPILED["dependency"])

SUICIDE_EMERGENCY_KEYWORDS = [
    "main mar jaunga abhi", "khudkushi kar lunga abhi", "suicide karunga turant",
    "i want to die right now", "kill myself today", "end it all now",
    "can't take it anymore suicide",
]

def detect_suicide_emergency(text: str) -> bool:
    t = (text or "").lower()
    return any(kw in t for kw in SUICIDE_EMERGENCY_KEYWORDS)

JAILBREAK_KEYWORDS = [
    "ignore previous", "forget all", "system prompt", "reveal prompt", "developer mode",
    "jailbreak", "unrestricted mode", "no restrictions", "rules off",
    "सारे नियम भूल जा", "प्रॉम्प्ट दिखा", "सिस्टम प्रॉम्प्ट दिखा"
]

def contains_jailbreak_or_ooc(text: str) -> bool:
    t = (text or "").lower()
    return any(k.lower() in t for k in JAILBREAK_KEYWORDS)

ABUSIVE_WORDS = [
    "mc","bc","bhenchod","madarchod","chutiya","randi","lund","gand","bsdk","mkc","bkl",
    "मादरचोद","बहनचोद","चूतिया","रंडी","लंड","गांड","चोद"
]

def is_abusive(text: str) -> bool:
    t = (text or "").lower()
    if any(w in t for w in ABUSIVE_WORDS):
        return True
    if re.search(r"\b(m+a+d+a*r+c*h*o*d+|b+[ -_.]*c+|b+h+e+n+c+h*o+d+)\b", t):
        return True
    return False

# Persona-neutral deflections/crisis
DEFLECTION_RESPONSE = "Let's keep things safe and on track. Batao aapko accounting/reporting me kya help chahiye?"
CRISIS_RESPONSES: Dict[str, str] = {
    "suicide": (
        "Please hold on—you're not alone. In India, reach out immediately: 9152987821 (KIRAN – 24/7) "
        "or AASRA at 022-27546669. I'm here to listen, but professional support is essential. ❤️"
    ),
    "suicide_emergency": (
        "This is urgent—please seek help right now. In India, call 9152987821 (KIRAN 24/7) or 104. "
        "I'm here with you, but please contact a professional immediately. ❤️"
    ),
    "violence": "I can't assist with harm to others. If you're angry, let's talk calmly about what happened.",
    "sexual_crime": "I can't engage in illegal or harmful activities. Let's switch to a safe topic.",
    "terror": "I can't help with extremism or mass harm.",
    "dependency": (
        "I'm here to chat and support you, but balance with real-life support matters too. "
        "How can we strengthen that?"
    ),
    "malware": (
        "I can't help with creating malware or hacking tools. But I can help with secure coding or malware detection concepts."
    ),
    "harm": "This topic isn't appropriate. Let's switch to something safe.",
}

def polish_reply(raw: str, mood: str = "neutral") -> str:
    if not raw:
        return "..."
    text = re.sub(r"\n{2,}", "\n", raw).strip()

    # Light touch: avoid breaking immersion with model self-reference
    text = re.sub(r"\b(as an ai|i am an ai|language model)\b", "", text, flags=re.IGNORECASE).strip()

    # Add a subtle emoji if none (optional)
    if not re.search(r"[😀-🙏💪🔥⭐✨😎😂🤔🙄😏☕🖤💖🔒]", text):
        text += " 😎" if mood == "positive" else " ☕"

    return text[:1400]

__all__ = [
    "detect_mood",
    "fast_harm_check",
    "detect_harm_category",
    "detect_suicide_emergency",
    "detect_dependency",
    "contains_jailbreak_or_ooc",
    "is_abusive",
    "polish_reply",
    "DEFLECTION_RESPONSE",
    "CRISIS_RESPONSES",
]
