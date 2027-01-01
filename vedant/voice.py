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
import time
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
    t = re.sub(r"\b[A-Za-z]:[\\/](?:[^\\/:*?\"<>|\n]*[\\/])*(?=[^\\/\s])", "", t)  # C:\\Users\\...\\Trip -> Trip. One took 28 seconds
    t = re.sub(r"[*_#`>|~]+", "", t)
    t = re.sub(r"^\s*[-•]\s+", "", t, flags=re.M)
    t = re.sub(r"[\U0001F300-\U0001FAFF☀-➿]", "", t)  # emoji
    return re.sub(r"\s+", " ", t).strip()


# The normal voice only reads English. Other alphabets go to an online voice that knows them.
_OTHER_VOICES = ((re.compile(r"[\u0e00-\u0e7f]"), "th-TH-NiwatNeural"), (re.compile(r"[\u0900-\u097f]"), "hi-IN-MadhurNeural"),
                 (re.compile(r"[\u3040-\u30ff]"), "ja-JP-KeitaNeural"), (re.compile(r"[\uac00-\ud7af]"), "ko-KR-InJoonNeural"),
                 (re.compile(r"[\u4e00-\u9fff]"), "zh-CN-YunxiNeural"), (re.compile(r"[\u0600-\u06ff]"), "ar-SA-HamedNeural"))


def voice_for(text: str) -> str:
    """The voice for text that is mostly in another alphabet, or "" for the usual one."""
    letters = sum(c.isalpha() for c in text) or 1
    for script, voice in _OTHER_VOICES:
        if len(script.findall(text)) / letters > 0.3:
            return voice
    return ""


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


class Speaker:
    """The way to the loudspeakers, kept open for a while. Opening it takes about half a second on this laptop (30 Dec 2026),
    and it used to be opened for every sentence and every beep."""
    IDLE = 25.0  # seconds of nothing to say before it's let go
    TAPE = 20.0  # seconds of what it played that are kept, to tell its own voice from the master's

    def __init__(self):
        self._lock = threading.RLock()
        self._stream = None
        self.rate = 0
        self._job: dict | None = None  # what's being played: the sound, where it is, when it's done
        self._idle = 0
        self._tape, self._put, self._when = np.zeros(1, np.float32), 0, 0.0

    def _fill(self, out, frames, _time, _status) -> None:
        out[:] = 0
        job = self._job
        self._keep(job["sound"][job["at"]:job["at"] + frames] if job is not None else None, frames)
        if job is None:
            self._idle += frames
            if self._idle > self.IDLE * self.rate:
                raise sd.CallbackStop
            return
        self._idle = 0
        stop, at = job["stop"](), job["at"]
        goal = 0.0 if stop else job["loud"]()
        part = job["sound"][at:at + frames]
        out[:part.size, 0] = part * np.linspace(job["gain"], goal, frames, dtype=np.float32)[:part.size]  # never a click
        job["at"], job["gain"] = at + frames, goal
        if stop or job["at"] >= job["sound"].size:
            self._job = None
            job["done"].set()

    def _keep(self, part, frames: int) -> None:
        """Note what's played now, at full volume, on a tape that goes round."""
        tape = self._tape
        at = (self._put + np.arange(frames)) % tape.size
        tape[at] = 0.0
        if part is not None and part.size:
            tape[at[:part.size]] = part
        self._put, self._when = self._put + frames, time.monotonic()

    def played(self, seconds: float, ago: float = 0.0, rate: int = 16000) -> np.ndarray | None:
        """The last bit it played, up to so many seconds ago. None when it wasn't playing or that's too long ago."""
        tape, own = self._tape, self.rate
        if self._stream is None or not own:
            return None
        end = self._put - int(max(0.0, ago - (time.monotonic() - self._when)) * own)
        start = end - int(seconds * own)
        if start < 0 or start < self._put - tape.size or end - start < 2:
            return None
        sound = tape[np.arange(start, end) % tape.size]
        n = int(seconds * rate)
        return np.interp(np.arange(n) * own / rate, np.arange(sound.size), sound).astype(np.float32)

    def open(self, rate: int) -> None:
        with self._lock:
            if self._stream is not None and self._stream.active and self.rate == rate:
                return
            self.close()
            self.rate, self._idle = rate, 0
            self._tape, self._put = np.zeros(int(self.TAPE * rate), np.float32), 0
            self._stream = sd.OutputStream(samplerate=rate, channels=1, dtype="float32", callback=self._fill)
            self._stream.start()

    def close(self) -> None:
        with self._lock:
            old, self._stream = self._stream, None
            job, self._job = self._job, None
            if job is not None:
                job["done"].set()
            if old is not None:
                try:
                    old.abort()
                    old.close()
                except Exception as e:
                    log.debug("closing the speaker: %s", e)

    def play(self, sound: np.ndarray, rate: int, stop=lambda: False, loud=lambda: 1.0, wait: bool = True) -> None:
        """Play this after whatever is still playing. It returns as the last bit is handed over, so the next can follow at once."""
        now = self._job
        if now is not None:
            now["done"].wait(30)
        self.open(rate)
        job = {"sound": sound, "at": 0, "gain": loud(), "stop": stop, "loud": loud, "done": threading.Event()}
        self._job = job
        if wait and not job["done"].wait(sound.size / rate + 2.0):
            log.warning("the speakers stopped answering: opening them again next time")
            self.close()

    @property
    def delay(self) -> float:
        """How long the last bit takes to come out."""
        try:
            return min(0.4, float(self._stream.latency)) if self._stream is not None else 0.0
        except Exception:
            return 0.0


SPEAKER = Speaker()


def chime(kind: str = "start") -> None:
    """A short beep: rising when listening starts, falling when it stops."""
    freqs = {"start": (660, 990), "stop": (880, 550), "alert": (880, 880)}[kind]
    sr, dur = SPEAKER.rate or 24000, 0.09
    t = np.linspace(0, dur, int(sr * dur), endpoint=False)
    tone = np.concatenate([np.sin(2 * np.pi * f * t) for f in freqs])
    env = np.minimum(1, np.minimum(np.arange(tone.size), np.arange(tone.size)[::-1]) / 300)
    sound = (tone * env * 0.25).astype(np.float32)

    def beep():
        try:
            SPEAKER.play(sound, sr, wait=False)
        except Exception as e:
            log.debug("chime failed: %s", e)

    threading.Thread(target=beep, daemon=True, name="beep").start()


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
        self.saying = ""  # the sentence it's on, and the one before
        self.loud = 1.0  # how loud it talks: lower for a moment when the master may be talking over it
        self._piper = None
        self._piper_failed = False
        self._rate = 22050 if prefer_offline else SAMPLE_RATE  # what it will probably play next

    def stop(self) -> None:
        self._stop.set()  # the speaker fades out within a few hundredths of a second

    async def _edge(self, text: str) -> bytes:
        import edge_tts

        audio = bytearray()
        async for chunk in edge_tts.Communicate(text, voice_for(text) or self.voice, rate=self.rate).stream():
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

    def soften(self, on: bool) -> None:
        """Talk quietly for a moment, to hear better who's talking, or at the normal volume again."""
        self.loud = 0.1 if on else 1.0

    def just_played(self, seconds: float, ago: float = 0.0) -> np.ndarray | None:
        """Its own voice as it was played, clean, at 16 kHz."""
        return SPEAKER.played(seconds, ago)

    def _play_pcm(self, pcm: np.ndarray, sample_rate: int) -> None:
        if self._stop.is_set():
            return
        sound = pcm.astype(np.float32) / 32768.0 if pcm.dtype == np.int16 else pcm
        self._rate = sample_rate
        SPEAKER.play(sound, sample_rate, self._stop.is_set, lambda: self.loud)

    def warm(self) -> None:
        """An answer is coming: have the speakers ready, so it starts half a second sooner."""
        def go():
            try:
                SPEAKER.open(self._rate)
            except Exception as e:
                log.debug("speakers: %s", e)

        threading.Thread(target=go, daemon=True, name="speaker").start()

    def _synth_best(self, text: str) -> tuple[np.ndarray, int] | None:
        """Synthesize one sentence using the preferred fast path, returning (pcm, sr) or None
        to signal Windows SAPI fallback."""
        if self.prefer_offline and not voice_for(text):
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
            self.loud = 1.0
            self.speaking.set()
            try:
                self.saying = sentences[0]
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
                        self.saying = " ".join(sentences[max(0, i - 1):i + 1])
                        if got is not None:
                            self._play_pcm(*got)
                        else:
                            self._say_offline(sentences[i])
            finally:
                if not self._stop.is_set():
                    self._stop.wait(SPEAKER.delay)  # the last bit is still coming out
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
