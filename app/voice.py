"""Speech to text for a spoken question sent to POST /ask.

Live questions try OpenRouter Fish Audio Transcribe 2 Pro when the account can run audio.
If the account has no audio credit, or the hosted call fails, WAV is transcribed offline
with PocketSphinx. Hosted calls use a short timeout so /ask does not wait on a paid gate.
Document ingest of the helpline recording stays on the existing Groq / PocketSphinx path.
"""
import base64
import json
import os
import re
import tempfile
import urllib.error
import urllib.request

ALLOWED = {"wav", "mp3", "webm", "ogg", "m4a", "flac", "aac"}
PROMPT = (
    "LaneSure claims desk. Claim IDs such as CL-26-0004802. Policy IDs such as LS-PC-26-000123. "
    "Garage IDs such as G-114. Terms: payable, deductible, Nil Depreciation, consumables, cashless."
)
DATA_URI = re.compile(r"^data:audio/([a-z0-9.+-]+);base64,(.+)$", re.I | re.S)
HOSTED_TIMEOUT = 8
CREDITS_TIMEOUT = 3
MIN_AUDIO_CREDITS = 0.50
_hosted_audio_ok = None


def transcribe_voice(voice, voice_format=None):
    """Return the transcript of a base64 voice payload, or an empty string if it cannot be heard."""
    try:
        data, fmt = decode_voice(voice, voice_format)
    except Exception as e:
        print("voice decode failed:", type(e).__name__)
        return ""
    text = asr_openrouter(data, fmt)
    if text:
        return text.strip()
    if fmt == "wav":
        return (asr_sphinx_bytes(data) or "").strip()
    return ""


def decode_voice(voice, voice_format=None):
    raw = (voice or "").strip()
    if not raw:
        raise ValueError("empty voice")
    fmt = (voice_format or "").strip().lower().lstrip(".")
    m = DATA_URI.match(raw)
    if m:
        if not fmt:
            fmt = _norm_format(m.group(1))
        raw = m.group(2)
    data = base64.b64decode(raw, validate=False)
    if not data:
        raise ValueError("empty audio")
    if not fmt:
        fmt = detect_format(data) or "wav"
    fmt = _norm_format(fmt) or "wav"
    return data, fmt


def detect_format(data):
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "wav"
    if data[:3] == b"ID3" or data[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return "mp3"
    if data[:4] == b"OggS":
        return "ogg"
    if data[:4] == b"fLaC":
        return "flac"
    if len(data) >= 8 and data[4:8] == b"ftyp":
        return "m4a"
    if data[:4] == b"\x1aE\xdf\xa3":
        return "webm"
    return None


def asr_openrouter(data, fmt):
    global _hosted_audio_ok
    key = os.environ.get("OPENROUTER_API_KEY")
    if not key or _hosted_audio_ok is False:
        return None
    if _hosted_audio_ok is None and not hosted_audio_available(key):
        _hosted_audio_ok = False
        return None
    model = os.environ.get("STT_MODEL", "fish-audio/transcribe-2-pro:free")
    body = {
        "model": model,
        "input_audio": {"data": base64.b64encode(data).decode("ascii"), "format": fmt},
        "prompt": PROMPT,
    }
    req = urllib.request.Request(
        "https://openrouter.ai/api/v1/audio/transcriptions",
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=HOSTED_TIMEOUT) as resp:
            payload = json.loads(resp.read().decode())
        text = (payload.get("text") or "").strip()
        if text:
            _hosted_audio_ok = True
        return text or None
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode()[:300]
        except Exception:
            pass
        print("openrouter transcribe unavailable: HTTP", e.code, detail)
        if e.code in (401, 402, 403):
            _hosted_audio_ok = False
        return None
    except Exception as e:
        print("openrouter transcribe unavailable:", type(e).__name__)
        return None


def hosted_audio_available(key):
    """OpenRouter audio needs a small credit balance even for a $0 model. Skip the call when it cannot succeed."""
    req = urllib.request.Request(
        "https://openrouter.ai/api/v1/credits",
        headers={"Authorization": f"Bearer {key}"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=CREDITS_TIMEOUT) as resp:
            payload = json.loads(resp.read().decode())
        credits = float(((payload.get("data") or {}).get("total_credits")) or 0)
        if credits < MIN_AUDIO_CREDITS:
            print("openrouter audio skipped: account credit is below $0.50")
            return False
        return True
    except Exception as e:
        print("openrouter credits check unavailable:", type(e).__name__)
        return True


def asr_sphinx_bytes(data):
    try:
        from knowledge import asr_sphinx
    except Exception as e:
        print("offline speech recognition unavailable:", type(e).__name__)
        return ""
    fd, path = tempfile.mkstemp(suffix=".wav")
    try:
        os.write(fd, data)
        os.close(fd)
        return asr_sphinx(path) or ""
    except Exception as e:
        print("offline speech recognition unavailable:", type(e).__name__)
        try:
            os.close(fd)
        except OSError:
            pass
        return ""
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def _norm_format(fmt):
    fmt = (fmt or "").strip().lower().lstrip(".")
    aliases = {"wave": "wav", "x-wav": "wav", "mpeg": "mp3", "mp4": "m4a", "x-m4a": "m4a", "oga": "ogg"}
    fmt = aliases.get(fmt, fmt)
    return fmt if fmt in ALLOWED else ""
