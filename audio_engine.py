"""Audio synthesis, word-timing extraction, and procedural SFX mixing."""

from __future__ import annotations

import asyncio
import base64
import json
import math
import os
import platform
import shutil
import subprocess
import urllib.request
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional

import edge_tts
import imageio_ffmpeg
import numpy as np

SAMPLE_RATE = 44100


class JobCancelled(RuntimeError):
    """Raised cleanly when user sends /stop mid-pipeline."""

LANGUAGE_VOICES = {
    "en": ("en-US-AndrewMultilingualNeural", "en-IN-NeerjaExpressiveNeural"),
    "hi": ("hi-IN-MadhurNeural", "hi-IN-SwaraNeural"),
    "kn": ("kn-IN-GaganNeural", "kn-IN-SapnaNeural"),
    "ta": ("ta-IN-ValluvarNeural", "ta-IN-PallaviNeural"),
    "te": ("te-IN-MohanNeural", "te-IN-ShrutiNeural"),
}

# 100% Free Microsoft Edge TTS energetic Indian male "Bunty-style" preset (zero external API keys)
BUNTY_VOICES = {
    "en": "en-IN-PrabhatNeural",
    "hi": "hi-IN-MadhurNeural",
    "kn": "kn-IN-GaganNeural",
    "ta": "ta-IN-ValluvarNeural",
    "te": "te-IN-MohanNeural",
}

GEMINI_VOICE_POOL = ("Elio", "Cleo", "Puck", "Kore", "Zephyr", "Charon", "Fenrir", "Aoede")
DEFAULT_GEMINI_PAIR = ("Elio", "Cleo")

LANGUAGE_ALIASES = {
    "en": "en", "english": "en",
    "hi": "hi", "hindi": "hi",
    "kn": "kn", "kannada": "kn",
    "ta": "ta", "tamil": "ta",
    "te": "te", "telugu": "te",
}


def normalize_language(lang: str | None) -> str:
    return LANGUAGE_ALIASES.get((lang or "en").strip().lower(), "en")


def resolve_scene_voice(story: dict, scene: dict, scene_idx: int) -> tuple[str, str, str]:
    """Resolve (voice, rate, pitch) for a scene, keeping the whole video in one language."""
    lang = normalize_language(story.get("language", "en"))
    pair = LANGUAGE_VOICES.get(lang, LANGUAGE_VOICES["en"])
    bunty_v = BUNTY_VOICES.get(lang, "en-IN-PrabhatNeural")
    voice_mode = str(story.get("voice_mode", "dual_host")).strip().lower()

    if scene.get("voice"):
        voice = str(scene["voice"])
        default_rate = "+14%" if scene_idx == 0 else "+5%"
        default_pitch = "+2Hz" if scene_idx == 0 else "+0Hz"
    elif voice_mode == "bunty":
        voice = bunty_v
        default_rate = "+14%" if scene_idx == 0 else "+12%"
        default_pitch = "+6Hz" if scene_idx == 0 else "+5Hz"
    elif voice_mode == "dual_bunty":
        host_idx = int(scene.get("host", scene_idx % 2)) % 2
        if host_idx == 0:
            voice = bunty_v
            default_rate = "+14%" if scene_idx == 0 else "+12%"
            default_pitch = "+6Hz" if scene_idx == 0 else "+5Hz"
        else:
            voice = pair[1]
            default_rate = "+10%"
            default_pitch = "+2Hz"
    elif voice_mode == "gemini":
        use_gemini_regional = os.getenv("GEMINI_TTS_REGIONAL", "").strip().lower() in ("1", "true", "yes")
        if lang == "en" or use_gemini_regional:
            raw_pair = story.get("gemini_voices")
            pair_list = [str(v).strip() for v in raw_pair if str(v).strip() in GEMINI_VOICE_POOL][:2] if isinstance(raw_pair, list) else []
            if not pair_list:
                pair_list = list(DEFAULT_GEMINI_PAIR)
            host_idx = int(scene.get("host", scene_idx % 2)) % len(pair_list)
            voice = f"gemini:{pair_list[host_idx]}"
            default_rate = "+10%" if scene_idx == 0 else "+5%"
            default_pitch = "+0Hz"
        else:
            # Regional Indian languages default to native Indian Edge TTS for crisp regional accents & timings
            host_idx = int(scene.get("host", scene_idx % 2)) % 2
            voice = pair[host_idx]
            default_rate = "+14%" if scene_idx == 0 else "+6%"
            default_pitch = "+2Hz" if scene_idx == 0 else "+0Hz"
    elif voice_mode in ("dual_host", "dual"):
        host_idx = int(scene.get("host", scene_idx % 2)) % 2
        voice = pair[host_idx]
        default_rate = "+14%" if scene_idx == 0 else "+6%"
        default_pitch = "+2Hz" if scene_idx == 0 else "+0Hz"
    else:
        voice = str(story.get("voice") or pair[1])
        default_rate = "+14%" if scene_idx == 0 else "+5%"
        default_pitch = "+2Hz" if scene_idx == 0 else "+0Hz"

    # Let scene 0 (fast hook) and Bunty preset keep punchy speed/pitch even if story defaults rate="+5%"
    raw_rate = str(scene.get("rate") or "").strip()
    if not raw_rate:
        if voice_mode in ("bunty", "dual_bunty") or scene_idx == 0:
            raw_rate = default_rate
        else:
            raw_rate = str(story.get("rate") or default_rate)
    pitch = str(scene.get("pitch") or default_pitch)
    return voice, raw_rate, pitch


@dataclass
class WordTiming:
    text: str
    start: float  # seconds relative to full video
    end: float


@dataclass
class SceneAudio:
    index: int
    start: float
    duration: float
    words: List[WordTiming]


def _sapi_fallback_wav(text: str, wav_path: Path) -> List[WordTiming]:
    """Offline Windows System.Speech fallback if cloud Edge TTS is unavailable."""
    ps_script = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "$s.Rate = 2; "
        f"$s.SetOutputToWaveFile('{str(wav_path).replace(chr(39), chr(39)*2)}'); "
        "$s.Speak($env:TTS_TEXT); "
        "$s.Dispose()"
    )
    env = dict(**__import__("os").environ, TTS_TEXT=text)
    subprocess.run(["powershell", "-NoProfile", "-Command", ps_script], env=env, check=True, capture_output=True)
    with wave.open(str(wav_path), "rb") as wf:
        dur = wf.getnframes() / float(wf.getframerate() or 22050)
    tokens = text.split()
    if not tokens:
        return []
    step = dur / len(tokens)
    return [WordTiming(text=tok, start=i * step, end=(i + 1) * step) for i, tok in enumerate(tokens)]


async def _stream_edge_tts(text: str, voice: str, rate: str, pitch: str) -> tuple[bytes, List[WordTiming]]:
    """Stream one Edge TTS synthesis pass (meant to be bounded by asyncio.wait_for)."""
    communicate = edge_tts.Communicate(
        text, voice=voice, rate=rate, pitch=pitch, boundary="WordBoundary"
    )
    words: List[WordTiming] = []
    audio_bytes = bytearray()
    async for chunk in communicate.stream():
        ctype = chunk.get("type")
        if ctype == "audio":
            audio_bytes.extend(chunk["data"])
        elif ctype == "WordBoundary":
            offset_s = chunk["offset"] / 10_000_000.0
            dur_s = chunk["duration"] / 10_000_000.0
            words.append(WordTiming(text=chunk["text"], start=offset_s, end=offset_s + max(dur_s, 0.08)))
    return bytes(audio_bytes), words


def _synthesize_gemini_tts_sync(text: str, voice_name: str, out_path: Path, timeout: float = 40.0) -> List[WordTiming]:
    """Synthesize pure script text via Google AI Studio Gemini TTS (no style prefix spoken aloud)."""
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY not set")
    model = os.getenv("GEMINI_TTS_MODEL", "gemini-3.8-flash-tts").strip() or "gemini-3.8-flash-tts"
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    payload = {
        "contents": [{"parts": [{"text": text}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice_name}}},
        },
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    part = data["candidates"][0]["content"]["parts"][0]["inlineData"]
    raw = base64.b64decode(part["data"])
    mime = str(part.get("mimeType", "")).lower()
    if "pcm" in mime or "l16" in mime or not raw.startswith(b"RIFF"):
        with wave.open(str(out_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(24000)
            wf.writeframes(raw)
    else:
        out_path.write_bytes(raw)
    pcm_tmp = _mp3_to_pcm_mono(out_path)
    dur = len(pcm_tmp) / SAMPLE_RATE
    toks = text.split()
    if not toks:
        return []
    step = dur / len(toks)
    return [WordTiming(text=tok, start=k * step, end=(k + 1) * step) for k, tok in enumerate(toks)]


async def _synthesize_scene(
    text: str,
    voice: str,
    rate: str,
    mp3_path: Path,
    pitch: str = "+0Hz",
    language: str = "en",
    attempt_timeout: float = 15.0,
) -> List[WordTiming]:
    """Synthesize a single scene's narration with Gemini/Edge TTS, bounded timeouts, and fallbacks."""
    norm_lang = normalize_language(language)
    lang_pair = LANGUAGE_VOICES.get(norm_lang, LANGUAGE_VOICES["en"])
    if voice.startswith("gemini:"):
        gemini_name = voice.split(":", 1)[1].strip() or "Elio"
        try:
            return await asyncio.to_thread(_synthesize_gemini_tts_sync, text, gemini_name, mp3_path)
        except Exception as exc:
            print(f"[TTS] Gemini TTS ({gemini_name}) fell back to Edge TTS: {exc}", flush=True)
            voice = lang_pair[1]

    voice_candidates = []
    extra = (voice, lang_pair[1], lang_pair[0]) + (("en-IN-NeerjaNeural",) if norm_lang == "en" else ())
    for v in extra:
        if v and v not in voice_candidates:
            voice_candidates.append(v)

    last_exc: Exception | None = None
    for v in voice_candidates[:3]:
        for attempt in range(2):
            try:
                audio_bytes, words = await asyncio.wait_for(
                    _stream_edge_tts(text, v, rate, pitch),
                    timeout=attempt_timeout,
                )
                if audio_bytes:
                    mp3_path.write_bytes(audio_bytes)
                    # Fallback if a specific regional voice didn't emit WordBoundary events
                    if not words:
                        pcm_tmp = _mp3_to_pcm_mono(mp3_path)
                        dur = len(pcm_tmp) / SAMPLE_RATE
                        toks = text.split()
                        if toks:
                            step = dur / len(toks)
                            words = [WordTiming(text=tok, start=k * step, end=(k + 1) * step) for k, tok in enumerate(toks)]
                    return words
            except Exception as exc:
                last_exc = exc
                await asyncio.sleep(0.6 * (attempt + 1))

    if platform.system() == "Windows":
        return _sapi_fallback_wav(text, mp3_path)
    err_detail = f"{type(last_exc).__name__}: {last_exc}".rstrip(": ") if last_exc else "timeout"
    raise RuntimeError(f"TTS synthesis failed across all voices ({err_detail})")


def _mp3_to_pcm_mono(mp3_path: Path) -> np.ndarray:
    """Decode an MP3 file to float32 mono PCM at SAMPLE_RATE using bundled FFmpeg."""
    ffmpeg_exe = shutil.which("ffmpeg") or imageio_ffmpeg.get_ffmpeg_exe()
    cmd = [
        ffmpeg_exe,
        "-y",
        "-i",
        str(mp3_path),
        "-f",
        "s16le",
        "-acodec",
        "pcm_s16le",
        "-ac",
        "1",
        "-ar",
        str(SAMPLE_RATE),
        "pipe:1",
    ]
    proc = subprocess.run(cmd, capture_output=True, check=True)
    pcm = np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0
    return pcm


def _make_whoosh(duration: float = 0.28) -> np.ndarray:
    """Generate a subtle soft transition whoosh sound effect."""
    n = int(SAMPLE_RATE * duration)
    t = np.linspace(0.0, 1.0, n, dtype=np.float32)
    rng = np.random.default_rng(42)
    noise = rng.normal(0.0, 1.0, n).astype(np.float32)
    # Simple moving-average smoothing to shape filtered air whoosh
    kernel = np.ones(24, dtype=np.float32) / 24.0
    smooth = np.convolve(noise, kernel, mode="same")
    env = np.sin(np.pi * t) ** 2
    tone = np.sin(2.0 * np.pi * (220.0 + 380.0 * t) * (t * duration)) * 0.25
    return (smooth * 0.45 + tone) * env * 0.22


def _make_pop(duration: float = 0.09) -> np.ndarray:
    """Generate a crisp subtle UI pop sound."""
    n = int(SAMPLE_RATE * duration)
    t = np.linspace(0.0, duration, n, dtype=np.float32)
    freq = 680.0 * np.exp(-t * 18.0) + 180.0
    phase = 2.0 * np.pi * np.cumsum(freq) / SAMPLE_RATE
    env = np.exp(-t * 36.0)
    return np.sin(phase) * env * 0.20


def _make_boing(duration: float = 0.34) -> np.ndarray:
    """Generate a playful cartoon boing sound effect for comedy beats."""
    n = int(SAMPLE_RATE * duration)
    t = np.linspace(0.0, duration, n, dtype=np.float32)
    freq = 210.0 + 280.0 * (1.0 - np.exp(-t * 14.0)) + 45.0 * np.sin(2.0 * np.pi * 24.0 * t)
    phase = 2.0 * np.pi * np.cumsum(freq) / SAMPLE_RATE
    env = np.exp(-t * 6.5) * np.minimum(1.0, t / 0.015)
    return np.sin(phase) * env * 0.22


def _make_ding(duration: float = 0.42) -> np.ndarray:
    """Generate a crisp game-show ding chime for interactive polls."""
    n = int(SAMPLE_RATE * duration)
    t = np.linspace(0.0, duration, n, dtype=np.float32)
    tone = 0.65 * np.sin(2.0 * np.pi * 880.0 * t) + 0.35 * np.sin(2.0 * np.pi * 1318.5 * t)
    env = np.exp(-t * 8.0) * np.minimum(1.0, t / 0.008)
    return tone * env * 0.20


def _make_ambient_bed(total_seconds: float) -> np.ndarray:
    """Generate a warm, modern 4-chord newsroom rhythm bed at low background level."""
    n = int(math.ceil(total_seconds * SAMPLE_RATE))
    t = np.arange(n, dtype=np.float32) / SAMPLE_RATE

    # 2-second alternating chord progression (Am -> F -> C -> G)
    chords = [
        (110.0, 164.81, 261.63),
        (87.31, 174.61, 261.63),
        (130.81, 196.00, 329.63),
        (98.00, 196.00, 293.66),
    ]
    pad = np.zeros(n, dtype=np.float32)
    chord_len = 2.0
    idx = (t / chord_len).astype(np.int32) % len(chords)
    for c_i, (f1, f2, f3) in enumerate(chords):
        mask = (idx == c_i).astype(np.float32)
        pad += mask * (
            0.45 * np.sin(2.0 * np.pi * f1 * t)
            + 0.30 * np.sin(2.0 * np.pi * f2 * t)
            + 0.22 * np.sin(2.0 * np.pi * f3 * t)
        )

    # Gentle 120 BPM rhythmic pulse + subtle soft tick
    beat_phase = (t * 2.0) % 1.0
    pulse = 0.62 + 0.38 * np.exp(-beat_phase * 4.5)
    tick = np.exp(-beat_phase * 55.0) * np.sin(2.0 * np.pi * 1200.0 * t) * 0.14

    fade_len = min(int(0.6 * SAMPLE_RATE), n // 4)
    env = np.ones(n, dtype=np.float32)
    if fade_len > 0:
        env[:fade_len] = np.linspace(0.0, 1.0, fade_len)
        env[-fade_len:] = np.linspace(1.0, 0.0, fade_len)
    return ((pad * pulse + tick) * env * 0.028).astype(np.float32)


def _write_wav(wav_path: Path, samples: np.ndarray) -> None:
    clipped = np.clip(samples, -0.98, 0.98)
    int16 = (clipped * 32767.0).astype(np.int16)
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(int16.tobytes())


def _compute_frame_envelope(voice_only: np.ndarray, fps: int = 30) -> List[float]:
    """Compute smoothed per-frame speech loudness [0.0..1.0] for lip-sync."""
    samples_per_frame = max(1, SAMPLE_RATE // fps)
    n_frames = int(math.ceil(len(voice_only) / samples_per_frame))
    raw = []
    for f in range(n_frames):
        s0 = f * samples_per_frame
        s1 = min(len(voice_only), s0 + samples_per_frame)
        chunk = voice_only[s0:s1]
        rms = float(np.sqrt(np.mean(chunk * chunk))) if len(chunk) else 0.0
        raw.append(rms)
    if not raw:
        return []
    # Normalize against 92nd percentile so loud spikes don't crush normal syllables
    ref = float(np.percentile(raw, 92)) or 0.1
    norm = [min(1.0, max(0.0, (v - 0.012) / max(0.04, ref))) for v in raw]
    # Light 3-tap temporal smoothing for fluid mouth motion
    smoothed: List[float] = []
    for i in range(len(norm)):
        prev_v = norm[i - 1] if i > 0 else norm[i]
        next_v = norm[i + 1] if i + 1 < len(norm) else norm[i]
        smoothed.append(0.25 * prev_v + 0.5 * norm[i] + 0.25 * next_v)
    return smoothed


def build_audio_track(
    scenes: list[dict],
    voice: str,
    rate: str,
    work_dir: Path,
    fps: int = 30,
    progress_cb: Optional[Callable[[int, int], None]] = None,
    story: Optional[dict] = None,
    cancel_event: Optional[object] = None,
) -> tuple[Path, float, List[SceneAudio], List[float]]:
    """Synthesize all scenes, mix voiceover + SFX + ambient bed, and return timings."""
    work_dir.mkdir(parents=True, exist_ok=True)
    lead_in = 0.20
    gap_between = 0.18
    tail_out = 0.55

    story_cfg = story or {"voice": voice, "rate": rate, "language": "en", "voice_mode": "single_host"}
    lang = normalize_language(story_cfg.get("language", "en"))

    scene_pcms: List[np.ndarray] = []
    scene_words_local: List[List[WordTiming]] = []

    async def _run_all() -> None:
        total = len(scenes)
        for i, sc in enumerate(scenes):
            if cancel_event is not None and cancel_event.is_set():  # type: ignore[attr-defined]
                raise JobCancelled("Stopped by user (/stop)")
            if progress_cb:
                progress_cb(i + 1, total)
            mp3_path = work_dir / f"scene_{i:02d}.mp3"
            sc_voice, sc_rate, sc_pitch = resolve_scene_voice(story_cfg, sc, i)
            words = await _synthesize_scene(
                sc["narration"],
                sc_voice,
                sc_rate,
                mp3_path,
                pitch=sc_pitch,
                language=lang,
            )
            scene_words_local.append(words)
            await asyncio.sleep(0.25)

    asyncio.run(_run_all())

    for i in range(len(scenes)):
        if cancel_event is not None and cancel_event.is_set():  # type: ignore[attr-defined]
            raise JobCancelled("Stopped by user (/stop)")
        pcm = _mp3_to_pcm_mono(work_dir / f"scene_{i:02d}.mp3")
        scene_pcms.append(pcm)

    cursor = lead_in
    scene_audios: List[SceneAudio] = []
    total_voice_duration = lead_in
    for i, pcm in enumerate(scene_pcms):
        dur = len(pcm) / SAMPLE_RATE
        slot_dur = dur + (gap_between if i < len(scene_pcms) - 1 else tail_out)
        shifted_words = [
            WordTiming(text=w.text, start=cursor + w.start, end=cursor + w.end)
            for w in scene_words_local[i]
        ]
        scene_audios.append(
            SceneAudio(index=i, start=cursor - (lead_in if i == 0 else gap_between * 0.5), duration=slot_dur + (lead_in if i == 0 else gap_between * 0.5), words=shifted_words)
        )
        cursor += dur + gap_between
        total_voice_duration = cursor - gap_between + tail_out

    # Ensure exact contiguous timeline covering [0, total_duration]
    for i in range(len(scene_audios)):
        if i == 0:
            scene_audios[i].start = 0.0
        else:
            scene_audios[i].start = scene_audios[i - 1].start + scene_audios[i - 1].duration
        if i == len(scene_audios) - 1:
            scene_audios[i].duration = total_voice_duration - scene_audios[i].start

    n_total = int(math.ceil(total_voice_duration * SAMPLE_RATE))
    mix = _make_ambient_bed(total_voice_duration)[:n_total]
    voice_only = np.zeros(n_total, dtype=np.float32)

    sfx_bank = {
        "whoosh": _make_whoosh(),
        "pop": _make_pop(),
        "boing": _make_boing(),
        "ding": _make_ding(),
    }

    voice_cursor = int(lead_in * SAMPLE_RATE)
    for i, pcm in enumerate(scene_pcms):
        end_idx = min(voice_cursor + len(pcm), n_total)
        mix[voice_cursor:end_idx] += pcm[: end_idx - voice_cursor]
        voice_only[voice_cursor:end_idx] += pcm[: end_idx - voice_cursor]

        # Mix subtle SFX at scene boundary
        sfx_name = scenes[i].get("sfx", "whoosh" if i > 0 else "pop")
        sfx = sfx_bank.get(sfx_name, sfx_bank["whoosh"])
        sfx_start = int(scene_audios[i].start * SAMPLE_RATE)
        sfx_end = min(sfx_start + len(sfx), n_total)
        mix[sfx_start:sfx_end] += sfx[: sfx_end - sfx_start]

        voice_cursor += len(pcm) + int(gap_between * SAMPLE_RATE)

    # Normalize gently if needed
    peak = float(np.max(np.abs(mix))) if len(mix) else 1.0
    if peak > 0.92:
        mix = mix * (0.92 / peak)

    wav_path = work_dir / "mixed_audio.wav"
    _write_wav(wav_path, mix)
    voice_env = _compute_frame_envelope(voice_only, fps=fps)
    return wav_path, total_voice_duration, scene_audios, voice_env
