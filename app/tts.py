from __future__ import annotations
import asyncio, json, os, re, shutil, subprocess, sys
from pathlib import Path
from .config import GENERATED_DIR
from .utils import ffmpeg_path, run_command, atomic_json_save, load_json, srt_time

VOICE_CACHE = GENERATED_DIR / "voices.json"
SETTINGS_FILE = GENERATED_DIR / "tts_settings.json"

LANGUAGE_NAMES = {
    "af": "Afrikaans", "am": "Amharic", "ar": "Arabic", "az": "Azerbaijani",
    "bg": "Bulgarian", "bn": "Bengali", "bs": "Bosnian", "ca": "Catalan",
    "cs": "Czech", "cy": "Welsh", "da": "Danish", "de": "German",
    "el": "Greek", "en": "English", "es": "Spanish", "et": "Estonian",
    "fa": "Persian", "fi": "Finnish", "fil": "Filipino", "fr": "French",
    "ga": "Irish", "gl": "Galician", "gu": "Gujarati", "he": "Hebrew",
    "hi": "Hindi", "hr": "Croatian", "hu": "Hungarian", "id": "Indonesian",
    "is": "Icelandic", "it": "Italian", "ja": "Japanese", "jv": "Javanese",
    "ka": "Georgian", "kk": "Kazakh", "km": "Khmer", "kn": "Kannada",
    "ko": "Korean", "lo": "Lao", "lt": "Lithuanian", "lv": "Latvian",
    "mk": "Macedonian", "ml": "Malayalam", "mn": "Mongolian", "mr": "Marathi",
    "ms": "Malay", "mt": "Maltese", "my": "Burmese", "nb": "Norwegian",
    "ne": "Nepali", "nl": "Dutch", "pa": "Punjabi", "pl": "Polish",
    "pt": "Portuguese", "ro": "Romanian", "ru": "Russian", "si": "Sinhala",
    "sk": "Slovak", "sl": "Slovenian", "so": "Somali", "sq": "Albanian",
    "sr": "Serbian", "sv": "Swedish", "sw": "Swahili", "ta": "Tamil",
    "te": "Telugu", "th": "Thai", "tr": "Turkish", "uk": "Ukrainian",
    "ur": "Urdu", "uz": "Uzbek", "vi": "Vietnamese", "zh": "Chinese",
    "zu": "Zulu",
}

FALLBACK_VOICES = [
    {"ShortName":"en-US-AriaNeural","Locale":"en-US","Gender":"Female","FriendlyName":"English — Aria"},
    {"ShortName":"en-US-EmmaNeural","Locale":"en-US","Gender":"Female","FriendlyName":"English — Emma"},
    {"ShortName":"en-US-ChristopherNeural","Locale":"en-US","Gender":"Male","FriendlyName":"English — Christopher"},
    {"ShortName":"ur-PK-AsadNeural","Locale":"ur-PK","Gender":"Male","FriendlyName":"Urdu — Asad"},
    {"ShortName":"ur-PK-UzmaNeural","Locale":"ur-PK","Gender":"Female","FriendlyName":"Urdu — Uzma"},
    {"ShortName":"hi-IN-MadhurNeural","Locale":"hi-IN","Gender":"Male","FriendlyName":"Hindi — Madhur"},
    {"ShortName":"hi-IN-SwaraNeural","Locale":"hi-IN","Gender":"Female","FriendlyName":"Hindi — Swara"},
    {"ShortName":"ru-RU-DmitryNeural","Locale":"ru-RU","Gender":"Male","FriendlyName":"Russian — Dmitry"},
    {"ShortName":"ru-RU-SvetlanaNeural","Locale":"ru-RU","Gender":"Female","FriendlyName":"Russian — Svetlana"},
]

def list_voices():
    try:
        import edge_tts
        async def _get():
            return await edge_tts.list_voices()
        return asyncio.run(_get()) or FALLBACK_VOICES
    except Exception:
        return FALLBACK_VOICES


def language_name(locale):
    code = (locale or "").split("-")[0].lower()
    return LANGUAGE_NAMES.get(code, code.upper() if code else "Unknown")

def character_name(voice):
    friendly = (voice.get("FriendlyName") or "").strip()
    if "—" in friendly:
        name = friendly.split("—", 1)[1].strip()
        if name:
            return name
    if "-" in friendly and friendly.split("-", 1)[0].strip() in LANGUAGE_NAMES.values():
        friendly = friendly.split("-", 1)[1].strip()
    short = (voice.get("ShortName") or "").strip()
    if short:
        parts = short.split("-")
        if len(parts) >= 3:
            name = parts[2].removesuffix("Neural")
            return name or short
    return friendly or short or "Voice"

def languages(voices):
    out={}
    for v in voices:
        loc=v.get("Locale","")
        code=loc.split("-")[0]
        out.setdefault(code, language_name(loc))
    return out


def _make_communicate(edge_tts, text, voice, rate_percent, pitch_hz, with_boundaries):
    kwargs = dict(voice=voice, rate=f"{rate_percent:+d}%", pitch=f"{pitch_hz:+d}Hz")
    if with_boundaries:
        kwargs["boundary"] = "WordBoundary"
    return edge_tts.Communicate(text, **kwargs)


def synthesize_audio(text, voice, rate_percent, pitch_hz, out_audio, progress_callback=None):
    """Fast audio-only Edge TTS. Boundary metadata is deliberately not requested."""
    try:
        import edge_tts
    except Exception as e:
        raise RuntimeError("Edge TTS is not installed. Rebuild/reinstall the app with requirements.txt.") from e

    async def _run():
        communicate = _make_communicate(edge_tts, text, voice, rate_percent, pitch_hz, False)
        total_estimated_bytes = max(32_000, int((len(text) / 14.0) * 6000))
        written = 0
        last_pct = -1
        with open(out_audio, "wb") as audio:
            async for chunk in communicate.stream():
                if chunk["type"] == "audio":
                    data = chunk["data"]
                    audio.write(data)
                    written += len(data)
                    if progress_callback is not None:
                        pct = min(99, int((written / total_estimated_bytes) * 100))
                        if pct != last_pct:
                            last_pct = pct
                            progress_callback(pct)
        if progress_callback is not None:
            progress_callback(100)
    asyncio.run(_run())
    return str(out_audio)


def _shift_srt(srt_text, offset_ms):
    """Shift all SRT cue timestamps by offset_ms while preserving text."""
    if not offset_ms:
        return srt_text
    delta = int(offset_ms)
    def shift_stamp(stamp):
        h, m, rest = stamp.split(":")
        sec, ms = rest.split(",")
        total = ((int(h) * 60 + int(m)) * 60 + int(sec)) * 1000 + int(ms) + delta
        total = max(0, total)
        hh, rem = divmod(total, 3600000)
        mm, rem = divmod(rem, 60000)
        ss, msec = divmod(rem, 1000)
        return f"{hh:02d}:{mm:02d}:{ss:02d},{msec:03d}"
    lines = []
    for line in srt_text.splitlines():
        if " --> " in line:
            a, b = line.split(" --> ", 1)
            try:
                line = f"{shift_stamp(a)} --> {shift_stamp(b)}"
            except Exception:
                pass
        lines.append(line)
    return "\n".join(lines) + ("\n" if srt_text.endswith("\n") else "")


def create_srt(text, voice, rate_percent, pitch_hz, out_srt, cancel_event=None, offset_ms=0):
    """Create only subtitle timing data. Audio is not regenerated. offset_ms aligns subtitles with delayed narration."""
    try:
        import edge_tts
    except Exception as e:
        raise RuntimeError("Edge TTS is not installed. Rebuild/reinstall the app with requirements.txt.") from e

    async def _run():
        communicate = _make_communicate(edge_tts, text, voice, rate_percent, pitch_hz, True)
        submaker = edge_tts.SubMaker()
        async for chunk in communicate.stream():
            if cancel_event is not None and cancel_event.is_set():
                raise RuntimeError("SRT creation cancelled by user.")
            if chunk["type"] in ("WordBoundary", "SentenceBoundary"):
                submaker.feed(chunk)
        srt_text = submaker.get_srt()
        Path(out_srt).write_text(_shift_srt(srt_text, offset_ms), encoding="utf-8")
    asyncio.run(_run())
    return str(out_srt)


def synthesize(text, voice, rate_percent, pitch_hz, out_audio, out_srt):
    """Backward-compatible combined operation."""
    synthesize_audio(text, voice, rate_percent, pitch_hz, out_audio)
    create_srt(text, voice, rate_percent, pitch_hz, out_srt)
    return str(out_audio), str(out_srt)
