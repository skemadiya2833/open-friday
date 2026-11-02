"""Make spoken lines sound more human before they hit Kokoro / Edge / browser TTS.

Chat text stays as written; this only reshapes what the voice engines hear.
"""

from __future__ import annotations

import re

# Callsign / name phonetics the engines misread.
_PHONETICS = (
    (re.compile(r"\bPiegi\b", re.I), "Peegee"),
    (re.compile(r"\bPIEGI\b"), "Peegee"),
    (re.compile(r"\bF\.?R\.?I\.?D\.?A\.?Y\.?\b", re.I), "Friday"),
    (re.compile(r"\bWav2Lip\b", re.I), "wave to lip"),
    (re.compile(r"\bOllama\b", re.I), "Oh-lah-mah"),
    (re.compile(r"\bFreeCAD\b", re.I), "Free CAD"),
)

_URL = re.compile(r"https?://\S+", re.I)
_MD = re.compile(r"[*_`#>]+")
_DASH = re.compile(r"\s*[—–―]+\s*")
_ELLIPSIS = re.compile(r"\.{3,}|…+")
_MULTI_BANG = re.compile(r"!{2,}")
_MULTI_Q = re.compile(r"\?{2,}")
_SPACE = re.compile(r"\s+")


def humanize_for_speech(text: str) -> str:
    """Normalize punctuation and names so neural TTS breathes more naturally."""
    s = (text or "").strip()
    if not s:
        return ""

    s = _MD.sub("", s)
    s = _URL.sub("that link", s)
    s = _DASH.sub(", ", s)
    s = _ELLIPSIS.sub(". ", s)
    s = _MULTI_BANG.sub("!", s)
    s = _MULTI_Q.sub("?", s)

    for pat, rep in _PHONETICS:
        s = pat.sub(rep, s)

    # Prefer spoken endings — trailing emoticons / markup gone.
    s = re.sub(r"[:;=]-?[)(/\\]+$", "", s).strip()
    s = _SPACE.sub(" ", s).strip()

    # Help Kokoro end cleanly on fragments without terminal punctuation.
    if s and s[-1] not in ".!?\"'":
        if len(s.split()) >= 6:
            s += "."
    return s
