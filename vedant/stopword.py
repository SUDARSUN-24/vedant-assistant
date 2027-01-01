"""The word "stop", said while Vedant itself is talking.

It lasts a quarter of a second, and Vedant's own voice is in the microphone too, so Whisper wrote down Vedant's words
and left it out. This only listens for that one word: Google's small speech model (comes with openWakeWord, Apache 2.0)
turns every 80 ms into 96 numbers, and a tiny network in stopword.npz says how much the last second is like "stop".
The network was trained on about 600 people saying single words (Google's Speech Commands) and 30 reading aloud
(LibriSpeech, both CC BY 4.0), over Vedant's two voices. How well it does is in README.md.

Vedant's own "step" or "laptop" can sound like it. It knows what it's playing, so it listens to that as well: when the
clean sound is like "stop" too, it was Vedant.
"""
from __future__ import annotations

import hashlib
import logging
from collections import deque
from pathlib import Path

import numpy as np

log = logging.getLogger("vedant.stopword")

RATE, FRAME = 16000, 1280
NEED = 76 * 160 + 480  # samples for one step of the speech model
STEPS = 5  # the network looks at so many steps together
BACK = 6  # Vedant's own sound reaches the microphone up to this many steps later
OVER, OWN = 0.6, 0.3

_FROM = "https://github.com/dscripka/openWakeWord/releases/download/v0.5.1/"
FILES = {
    "melspectrogram.onnx": "ba2b0e0f8b7b875369a2c89cb13360ff53bac436f2895cced9f479fa65eb176f",
    "embedding_model.onnx": "70d164290c1d095d1d4ee149bc5e00543250a7316b59f31d056cff7bd3075c1f",
    "silero_vad.onnx": "a35ebf52fd3ce5f1469b2a36158dba761bc47b973ea3382b3186ca15b1f5af28",
}


def small_model(name: str, folder: Path | None = None) -> Path:
    """One of openWakeWord's files. They aren't in the package itself, so on a new laptop they're downloaded once."""
    import openwakeword

    there = Path(openwakeword.__file__).parent / "resources" / "models" / name
    if there.exists():
        return there
    if folder is None:
        from .settings import DATA

        folder = DATA / "voices"
    file = folder / name
    if not file.exists():
        import urllib.request

        log.info("downloading once: %s", name)
        with urllib.request.urlopen(_FROM + name, timeout=60) as r:
            data = r.read(20_000_000)
        if hashlib.sha256(data).hexdigest() != FILES[name]:
            raise RuntimeError(f"{name} didn't download correctly")
        file.parent.mkdir(parents=True, exist_ok=True)
        tmp = file.with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.replace(file)
    return file


class StopWord:
    def __init__(self, file: Path | None = None):
        self.file = file or Path(__file__).with_name("stopword.npz")
        self._mel = self._emb = None
        self._net: list = []
        self.clear()

    def load(self) -> "StopWord":
        if self._mel is None:
            import onnxruntime as ort

            options = ort.SessionOptions()
            options.intra_op_num_threads = options.inter_op_num_threads = 1
            with np.load(self.file, allow_pickle=False) as d:
                self._mean, self._spread = d["mu"].astype(np.float32), d["sd"].astype(np.float32)
                self._net = [[(d[f"w{s}_{i}"].astype(np.float32), d[f"b{s}_{i}"].astype(np.float32)) for i in range(int(d["layers"]))]
                             for s in range(int(d["n"]))]
            open_ = lambda name: ort.InferenceSession(str(small_model(name)), options, providers=["CPUExecutionProvider"])
            self._emb = open_("embedding_model.onnx")
            self._mel = open_("melspectrogram.onnx")
        return self

    def clear(self) -> None:
        self.sound = np.zeros(0, np.int16)  # the last 0.8 s
        self._steps: deque[np.ndarray] = deque(maxlen=STEPS)
        self._before = 0.0

    def _numbers(self, sound: np.ndarray) -> np.ndarray:
        """One row of 96 for each 80 ms (sound as loud as 16-bit)."""
        m = self._mel.run(None, {"input": sound[None].astype(np.float32)})[0].reshape(-1, 32) / 10 + 2
        at = range(0, m.shape[0] - 75, 8)
        return self._emb.run(None, {"input_1": np.stack([m[a:a + 76] for a in at])[..., None].astype(np.float32)})[0].reshape(len(at), 96)

    def _like(self, rows: np.ndarray) -> np.ndarray:
        """0..1 for each row of STEPS steps."""
        x, total = (rows - self._mean) / self._spread, 0.0
        for net in self._net:
            h = x
            for i, (w, b) in enumerate(net):
                h = h @ w + b
                h = np.maximum(h, 0) if i < len(net) - 1 else h
            total = total + h[:, 0]
        return 1 / (1 + np.exp(-np.clip(total / len(self._net), -30, 30)))

    def hear(self, frame: np.ndarray) -> bool:
        """Feed the next 80 ms from the microphone. True when the word was just said."""
        self.sound = np.concatenate([self.sound, frame])[-NEED:]
        if self.sound.size < NEED:
            return False
        self._steps.append(self._numbers(self.sound)[-1])
        if len(self._steps) < STEPS:
            return False
        now, before = float(self._like(np.concatenate(self._steps)[None])[0]), self._before
        self._before = now
        return now >= OVER and before >= OVER  # twice in a row

    # how much of its own sound own() wants, in seconds
    OWN_SECONDS = (NEED + (STEPS - 1 + BACK) * FRAME) / RATE

    def own(self, sound: np.ndarray) -> bool:
        """Was it Vedant's own voice? sound = what it just played, clean, -1..1 at 16 kHz."""
        if sound.size < NEED + (STEPS - 1) * FRAME:
            return False
        n = self._numbers(sound * 32768.0)
        rows = np.stack([n[r - STEPS + 1:r + 1].reshape(-1) for r in range(STEPS - 1, n.shape[0])])
        return bool(self._like(rows).max() >= OWN)
