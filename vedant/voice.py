"""Speaking: Microsoft's free neural voices via edge-tts, with Piper local neural TTS
as a natural offline voice (zero internet, ~60 MB on disk) and Windows SAPI as last-resort backup."""
from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import os
import re
import subprocess
import threading
from pathlib import Path

import numpy as np
import sounddevice as sd

from .settings import DATA

log = logging.getLogger("vedant.voice")

SAMPLE_RATE = 24000
VOICE_DIR = DATA / "voices"


def clean_for_speech(text: str) -> str:
    """Drop markdown, links and emoji so the voice doesn't read symbols aloud."""
    t = re.sub(r"\s*\[tools used:[^\]]*\]", "", text, flags=re.I)
    t = re.sub(r"```.*?```", " (code is on the screen) ", t, flags=re.S)
    t = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", t)            # [label](url) -> label
    t = re.sub(r"https?://\S+", "the link on screen", t)
    t = re.sub(r"[*_#`>|~]+", "", t)
    t = re.sub(r"^\s*[-•]\s+", "", t, flags=re.M)
    t = re.sub(r"[\U0001F300-\U0001FAFF☀-➿]", "", t)  # emoji
    return re.sub(r"\s+", " ", t).strip()


def split_sentences(text: str) -> list[str]:
    """Split a longer reply into speakable sentences so the first sentence starts playing
    immediately while the next one synthesizes in the background."""
    text = (text or "").strip()
    if len(text) < 90:
        return [text] if text else []
    raw = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'“])", text)
    out: list[str] = []
    for part in raw:
        part = part.strip()
        if not part:
            continue
        if out and len(out[-1]) < 35:
            out[-1] += " " + part
        else:
            out.append(part)
    return out or [text]


def chime(kind: str = "start") -> None:
    """A short beep: rising when listening starts, falling when it stops."""
    freqs = {"start": (660, 990), "stop": (880, 550), "alert": (880, 880)}[kind]
    sr, dur = 24000, 0.09
    t = np.linspace(0, dur, int(sr * dur), endpoint=False)
    tone = np.concatenate([np.sin(2 * np.pi * f * t) for f in freqs])
    env = np.minimum(1, np.minimum(np.arange(tone.size), np.arange(tone.size)[::-1]) / 300)
    try:
        sd.play((tone * env * 0.25).astype(np.float32), sr)
    except Exception as e:
        log.debug("chime failed: %s", e)


class Voice:
    def __init__(self, voice: str = "en-GB-RyanNeural", rate: str = "+8%",
                 offline_voice: str = "en_GB-alan-medium", prefer_offline: bool = False,
                 voice_dir: Path = VOICE_DIR):
        self.voice, self.rate = voice, rate
        self.offline_voice = offline_voice
        self.prefer_offline = prefer_offline
        self.voice_dir = Path(voice_dir)
        self.speaking = threading.Event()
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._piper = None
        self._piper_failed = False

    def stop(self) -> None:
        self._stop.set()
        try:
            sd.stop()
        except Exception:
            pass

    async def _edge(self, text: str) -> bytes:
        import edge_tts

        audio = bytearray()
        async for chunk in edge_tts.Communicate(text, self.voice, rate=self.rate).stream():
            if chunk["type"] == "audio":
                audio += chunk["data"]
        return bytes(audio)

    def synthesize(self, text: str, timeout: float = 12.0) -> np.ndarray:
        import miniaudio

        mp3 = asyncio.run(asyncio.wait_for(self._edge(text), timeout=timeout))
        if not mp3:
            raise RuntimeError("edge-tts returned no audio")
        dec = miniaudio.decode(mp3, output_format=miniaudio.SampleFormat.SIGNED16,
                               nchannels=1, sample_rate=SAMPLE_RATE)
        return np.frombuffer(dec.samples, dtype=np.int16)

    def _load_piper(self):
        """Lazy-load a lightweight local Piper ONNX neural voice (0 MB RAM until needed)."""
        if self._piper is not None:
            return self._piper
        if self._piper_failed or not self.offline_voice:
            return None
        try:
            from piper_tts import PiperVoice

            model_path = self.voice_dir / f"{self.offline_voice}.onnx"
            if not model_path.exists():
                self.voice_dir.mkdir(parents=True, exist_ok=True)
                from piper_tts.download_voices import download_voice

                actual = download_voice(self.offline_voice, self.voice_dir)
                model_path = self.voice_dir / f"{actual}.onnx"
            if not model_path.exists():
                self._piper_failed = True
                return None
            self._piper = PiperVoice.load(str(model_path))
            log.info("local neural voice ready: %s", model_path.stem)
            return self._piper
        except Exception as e:
            log.debug("local neural voice unavailable: %s", e)
            self._piper_failed = True
            return None

    def synthesize_offline(self, text: str) -> tuple[np.ndarray, int]:
        """Synthesize speech 100% locally with Piper ONNX. Returns (float32_pcm, sample_rate)."""
        piper = self._load_piper()
        if piper is None:
            raise RuntimeError("local Piper voice is not available")
        chunks = [c for c in piper.synthesize(text) if c.audio_float_array.size]
        if not chunks:
            raise RuntimeError("Piper returned no audio")
        sr = int(chunks[0].sample_rate)
        audio = np.concatenate([c.audio_float_array for c in chunks]).astype(np.float32)
        return audio, sr

    def _play_pcm(self, pcm: np.ndarray, sample_rate: int) -> None:
        if self._stop.is_set():
            return
        sd.play(pcm, sample_rate)
        duration = pcm.size / sample_rate
        waited = 0.0
        while waited < duration + 0.3 and not self._stop.is_set():
            sd.sleep(50)
            waited += 0.05
        sd.stop()

    def _synth_best(self, text: str) -> tuple[np.ndarray, int] | None:
        """Synthesize one sentence using the preferred fast path, returning (pcm, sr) or None
        to signal Windows SAPI fallback."""
        if self.prefer_offline:
            try:
                return self.synthesize_offline(text)
            except Exception as e:
                log.warning("local neural voice failed (%s), trying online voice", e)
        try:
            return self.synthesize(text), SAMPLE_RATE
        except Exception as e:
            log.warning("online voice failed (%s), trying local neural voice", e)
        if not self.prefer_offline:
            try:
                return self.synthesize_offline(text)
            except Exception as e:
                log.warning("local neural voice unavailable (%s), using the Windows voice", e)
        return None

    def say(self, text: str) -> None:
        """Speak and block until done (or stop() is called). Multi-sentence replies stream
        sentence-by-sentence so the first sentence begins immediately while the next prepares."""
        text = clean_for_speech(text)
        if not text:
            return
        sentences = split_sentences(text)
        with self._lock:
            self._stop.clear()
            self.speaking.set()
            try:
                if len(sentences) == 1:
                    got = self._synth_best(sentences[0])
                    if got is not None:
                        self._play_pcm(*got)
                    else:
                        self._say_offline(sentences[0])
                    return
                # Pipeline: synthesize next sentence while the current one plays
                with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                    nxt = pool.submit(self._synth_best, sentences[0])
                    for i in range(len(sentences)):
                        if self._stop.is_set():
                            break
                        got = nxt.result()
                        if i + 1 < len(sentences) and not self._stop.is_set():
                            nxt = pool.submit(self._synth_best, sentences[i + 1])
                        if self._stop.is_set():
                            break
                        if got is not None:
                            self._play_pcm(*got)
                        else:
                            self._say_offline(sentences[i])
            finally:
                self.speaking.clear()

    def _say_offline(self, text: str) -> None:
        cmd = ("Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis."
               "SpeechSynthesizer; $s.Speak($env:VEDANT_SAY)")
        env = dict(os.environ, VEDANT_SAY=text)
        proc = subprocess.Popen(["powershell", "-NoProfile", "-Command", cmd], env=env,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        while proc.poll() is None:
            if self._stop.is_set():
                proc.kill()
                break
            self._stop.wait(0.1)
