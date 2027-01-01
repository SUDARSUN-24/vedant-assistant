"""Whose voice is it? Vedant only listens to one: Master Sun's. Worked out on the laptop; no sound is kept or sent.

Two small speaker models (CAM++ from 3D-Speaker and ResNet34 from WeSpeaker, both Apache 2.0, about 55 MB
together, downloaded once) each turn a few seconds of speech into numbers that describe the voice.
Learning a voice saves only the average of those numbers, in data/voice_id.npz.

Measured 29 Dec 2026 on 24 real people (748 clips of 0.8 to 4 s, with room echo and noise). An order needs
LIMIT, which let in about 1 stranger's clip in 100. Deleting, quitting and switching off need SURE and a whole
sentence: about 1 in 1000. A good recording could still pass one check, so the second one asks for random words.
"""
from __future__ import annotations

import hashlib
import logging
import threading
from pathlib import Path

import numpy as np

log = logging.getLogger("vedant.voiceid")

RATE = 16000
_FROM = "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/"
# (file here, file there, its sha256, how it wants the sound)
MODELS = (
    ("voice_id_campplus.onnx", "3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx",
     "98daf9bcf1c8abf3db374fec4c27a5eda7c58705bb3f180d057b085a72a88bb5", ("soft", 1.0)),
    ("voice_id_resnet34.onnx", "wespeaker_en_voxceleb_resnet34_LM.onnx",
     "ce2c5db3fb2c438f1d58de35577c951bc27ea0d41ef74968de4a480a1a59e39b", ("hamming", 32768.0)),
)
LEAST = 0.4   # seconds of speech to say anything at all about the voice
ENOUGH = 0.8  # to call it Master Sun's
WHOLE = 1.6   # for the serious things, and to rule somebody out


# ------------------------------------------------------------------ sound -> features
def _mel_bank(bins: int = 80, size: int = 512, low: float = 20.0, high: float = RATE / 2) -> np.ndarray:
    def mel(f):
        return 1127.0 * np.log(1.0 + np.asarray(f, dtype=np.float64) / 700.0)

    edges = np.linspace(mel(low), mel(high), bins + 2)
    at = mel(np.arange(size // 2) * RATE / size)
    left, mid, right = edges[:-2, None], edges[1:-1, None], edges[2:, None]
    bank = np.maximum(0.0, np.minimum((at - left) / (mid - left), (right - at) / (right - mid)))
    return np.pad(bank, ((0, 0), (0, 1))).astype(np.float32)


_WINDOWS = {"soft": (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(400) / 399)) ** 0.85,
            "hamming": 0.54 - 0.46 * np.cos(2 * np.pi * np.arange(400) / 399)}
_BANK = _mel_bank()


def speech_only(audio: np.ndarray) -> np.ndarray:
    """The parts with a voice in them, so silence and room noise don't count as part of it."""
    n = audio.size // 320
    if not n:
        return audio[:0]
    loud = np.sqrt(np.mean(audio[:n * 320].reshape(n, 320) ** 2, axis=1) + 1e-12)
    top, floor = np.percentile(loud, 95), np.percentile(loud, 10)
    keep = loud > max(0.0015, top * 0.08, min(floor * 2.0, top * 0.5))  # 0.0015 = as good as silent
    keep = np.convolve(keep, np.ones(5), "same") > 0  # keep the soft edges of words
    return audio[:n * 320].reshape(n, 320)[keep].reshape(-1)


def features(audio: np.ndarray, window: str = "soft", scale: float = 1.0) -> np.ndarray:
    """The 80 numbers per 10 ms the models were trained on (the same sums as Kaldi's "fbank")."""
    n = 1 + (audio.size - 400) // 160
    frames = np.lib.stride_tricks.sliding_window_view(audio * scale, 400)[::160][:n].astype(np.float64)
    frames = frames - frames.mean(axis=1, keepdims=True)
    frames = np.concatenate([frames[:, :1] * 0.03, frames[:, 1:] - 0.97 * frames[:, :-1]], axis=1) * _WINDOWS[window]
    power = np.abs(np.fft.rfft(frames, 512)) ** 2
    feats = np.log(np.maximum(power @ _BANK.T, 1.2e-7)).astype(np.float32)
    return feats - feats.mean(axis=0, keepdims=True)


def in_a_room(speech: np.ndarray, rng: np.random.Generator, far: bool) -> np.ndarray:
    """The same words as they'd sound from across a room: echo, and some noise. For learning a voice up close
    and still knowing it from further away."""
    echo, direct, noise = (rng.uniform(.4, .8), rng.uniform(.4, .8), rng.uniform(6, 12)) if far else (rng.uniform(.3, .6), rng.uniform(.8, 1.6), rng.uniform(14, 22))
    n = int(echo * RATE)
    room = rng.standard_normal(n) * np.exp(-6.9 * np.arange(n) / n)
    room /= np.sqrt(np.sum(room ** 2))
    room[0] += direct
    size = speech.size + n
    out = np.fft.irfft(np.fft.rfft(speech, size) * np.fft.rfft(room, size), size)[:speech.size]
    out = out / (np.sqrt(np.mean(out ** 2)) + 1e-6) * 0.05
    return (out + rng.normal(0, 0.05 * 10 ** (-noise / 20), out.size)).astype(np.float32)


# ------------------------------------------------------------------ the models
class VoiceID:
    SURE = 0.50
    MORE = 0.05

    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.file = self.folder / "voice_id.npz"
        self._nets: list = []
        self._lock = threading.Lock()
        self._owner: list[np.ndarray] | None = None  # one voice per model
        self.rooms = False  # learned with in_a_room() too
        self.last = 0.0  # how close the last voice was, for the log
        self.seconds = 0.0  # how much speech was in it
        self._read()

    def _read(self) -> None:
        try:
            with np.load(self.file, allow_pickle=False) as d:
                voice = [np.asarray(d[f"voice{n}"], dtype=np.float32) for n in range(len(MODELS))]
            if all(v.ndim == 1 and v.size >= 64 and np.isfinite(v).all() for v in voice):
                self._owner = [v / np.linalg.norm(v) for v in voice]
                self.rooms = "rooms" in d.files
        except (OSError, ValueError, KeyError):
            self._owner = None

    @property
    def knows_owner(self) -> bool:
        return self._owner is not None

    def load(self) -> list:
        with self._lock:
            if not self._nets:
                import onnxruntime as ort

                options = ort.SessionOptions()
                options.intra_op_num_threads = 2
                self._nets = [ort.InferenceSession(str(self._model(*m[:3])), options, providers=["CPUExecutionProvider"]) for m in MODELS]
            return self._nets

    def _model(self, name: str, there: str, sha: str) -> Path:
        file = self.folder / "voices" / name
        if not file.exists():
            import urllib.request

            log.info("downloading a voice model once: %s", there)
            with urllib.request.urlopen(_FROM + there, timeout=60) as r:
                data = r.read(60_000_000)
            if hashlib.sha256(data).hexdigest() != sha:
                raise RuntimeError("the voice model didn't download correctly")
            file.parent.mkdir(parents=True, exist_ok=True)
            tmp = file.with_suffix(".tmp")
            tmp.write_bytes(data)
            tmp.replace(file)
        return file

    def _prints(self, speech: np.ndarray) -> list[np.ndarray]:
        out = []
        for net, m in zip(self.load(), MODELS):
            v = np.asarray(net.run(None, {net.get_inputs()[0].name: features(speech, *m[3])[None]})[0]).reshape(-1)
            out.append((v / np.linalg.norm(v)).astype(np.float32))
        return out

    @staticmethod
    def _speech(audio: np.ndarray) -> np.ndarray:
        if audio.dtype == np.int16:
            audio = audio.astype(np.float32) / 32768.0
        return speech_only(np.asarray(audio, dtype=np.float32))[-8 * RATE:]

    def closeness(self, audio: np.ndarray) -> float | None:
        """How much this voice is like the master's (1 = the same), or None if there's too little speech."""
        speech = self._speech(audio)
        self.seconds = speech.size / RATE
        if self._owner is None or self.seconds < LEAST:
            return None
        return self._like(speech)

    def _like(self, speech: np.ndarray) -> float:
        return float(np.mean([p @ o for p, o in zip(self._prints(speech), self._owner)]))

    def enough(self, audio: np.ndarray) -> bool:
        return self._speech(audio).size >= ENOUGH * RATE

    # ----- learning and checking -----
    def learn(self, clips: list[np.ndarray]) -> str:
        """Learn the master's voice from a few sentences. "" when done, or what went wrong."""
        heard = [s for s in map(self._speech, clips) if s.size >= ENOUGH * RATE]
        prints = [self._prints(s) for s in heard]
        if len(prints) < 4:
            return "I didn't hear enough of your voice"
        whole = lambda some: [(lambda v: v / np.linalg.norm(v))(np.mean([p[m] for p in some], axis=0)) for m in range(len(MODELS))]
        # Each clip against the others. Two people taking turns fail this 87 to 95 times in 100 (measured), one person never did.
        alike = [float(np.mean([a @ b for a, b in zip(p, whole(prints[:n] + prints[n + 1:]))])) for n, p in enumerate(prints)]
        good, kept = [p for p, a in zip(prints, alike) if a >= 0.5], [s for s, a in zip(heard, alike) if a >= 0.5]
        if len(good) < max(4, 0.7 * len(prints)):
            return "those didn't sound like one person, or it was too noisy"
        rng = np.random.default_rng(7)
        good += [self._prints(in_a_room(s, rng, far)) for s in kept for far in (False, True)]
        self._owner, self.rooms = [v.astype(np.float32) for v in whole(good)], True
        self.file.parent.mkdir(parents=True, exist_ok=True)
        if self.file.exists():  # in case the new one turns out worse
            self.file.replace(self.file.with_name("voice_id.before.npz"))
        tmp = self.file.with_name("voice_id.tmp.npz")
        np.savez(tmp, rooms=np.int8(1), **{f"voice{n}": v for n, v in enumerate(self._owner)})
        tmp.replace(self.file)
        log.info("learned the master's voice from %d clips (%.2f to %.2f alike)", len(kept), min(alike), max(alike))
        return ""

    @property
    def extra(self) -> float:
        """Makes up for the second try that a doubtful name gets, and for strangers being a bit closer to a voice
        learned with rooms: no more of them get in than before (26 people, 30 Dec 2026)."""
        return 0.04 if self.rooms else 0.02

    def limit(self, seconds: float) -> float:
        return self._base(seconds) + self.extra

    def ruled_out(self) -> bool:
        """The last voice was surely someone else's. Half a second, or a noisy room, can't tell that: "Vedant" alone
        from across a noisy room scored like a stranger for half of the people it belonged to."""
        return self.seconds >= WHOLE and self.last < 0.10

    def beyond_doubt(self) -> bool:
        """The last voice was the master's, even if the name before it didn't sound like it."""
        return self.seconds >= ENOUGH and self.last >= self._base(self.seconds) + 0.15

    @staticmethod
    def _base(seconds: float) -> float:
        """More speech makes everyone's score go up, strangers' too."""
        return 0.36 + 0.04 * min(1.0, max(0.0, (seconds - 0.8) / 0.4)) + 0.07 * min(1.0, max(0.0, (seconds - 1.2) / 2.8))

    def who(self, audio: np.ndarray) -> str:
        """"me", "other" (clearly someone else), "unsure", "short" (too little speech), "broken" (couldn't check),
        or "" when no voice has been learned yet."""
        if self._owner is None:
            return ""
        try:
            close = self.closeness(audio)
        except Exception as e:
            log.warning("couldn't check whose voice that was: %s", e)
            return "broken"
        if close is None:
            self.last = 0.0
            return "short"
        self.last = close
        if self.seconds < ENOUGH:
            # "Pause", "next": 24 people, 0.2 to 1 stranger in 100 gets this far, and the voice it learned nearly always does.
            return "me" if close >= 0.36 else "other" if close < 0.10 else "short"
        if close >= self.limit(self.seconds):
            return "me"
        return "other" if close < (0.22 if self.seconds >= 1.2 else 0.12) else "unsure"

    def clearly(self, audio: np.ndarray) -> str:
        """For what's said without the name first: a bit more certain, because a video or a guest goes on and on."""
        who = self.who(audio)
        return "unsure" if who == "me" and self.seconds >= ENOUGH and self.last < self._base(self.seconds) + self.MORE + (0.02 if self.rooms else 0.0) else who

    def sure(self, audio: np.ndarray) -> str:
        """For what can't be undone: "me" only for a whole sentence that's clearly the master's voice."""
        who = self.who(audio)
        if who in ("", "broken", "other"):
            return who or "unsure"
        if self.seconds < WHOLE:
            return "short"
        return "me" if self.last >= self.SURE + (0.02 if self.rooms else 0.0) else "unsure"
