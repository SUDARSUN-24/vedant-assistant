"""The hearing: NVIDIA's Parakeet TDT 0.6B v2 (CC BY 4.0), English only, on this laptop's processor.

Measured 30 Dec 2026 on real people with Indian accents, in a room with some noise: 5.0% of words wrong on 64
sentences by three Hindi speakers and about 0.4 s a sentence. Whisper small: 17.9% and 2.1 s.

What it's weak at is names it never saw. Two things help:
- When the wake word was just heard, the sentence is known to start with "Hey Vedant". Those pieces are put where
  they fit the sound best and it writes on from there. Left alone it wrote "Headed in, find my portfolio".
- The user's own words (projects, sites, apps) get a small push once a word has started like one of them.
"""
from __future__ import annotations

import hashlib
import logging
import threading
from pathlib import Path

import numpy as np

log = logging.getLogger("vedant.parakeet")

RATE = 16000
STEP = 0.08  # seconds of sound in each of the model's steps
_FROM = "https://huggingface.co/istupakov/parakeet-tdt-0.6b-v2-onnx/resolve/13288b36e8b7a7e90d46f10cae60d9c5ec7b1d45/"
FILES = {  # what, and its sha256
    "nemo128.onnx": "52a876971ab68a567d3654ae5790234601146ca2808381204e00fdc5b99a3c07",
    "vocab.txt": "ec182b70dd42113aff6c5372c75cac58c952443eb22322f57bbd7f53977d497d",
    "decoder_joint-model.int8.onnx": "097d6c656ab40d266b8030c369a4d836934cb7f3aaea7b8827a37784a1b6ee19",
    "encoder-model.int8.onnx": "4aa078000b297e76b2620d1d07becfb1fd612971845fd3e27fcca35e9114d89d",
}
NAME = (("▁He", "y", "▁V", "ed", "ant", ","), ("▁V", "ed", "ant", ","))  # the ways a call can start
NAME_BY = 3.2  # seconds: the name is somewhere in the first bit
WAIT = -1.5  # the most it costs to skip a step while looking for the name
FIRST, GO_ON = 1.0, 3.0  # the push for a known word: its first piece, and the ones after


def _log_softmax(x: np.ndarray) -> np.ndarray:
    x = x - x.max(-1, keepdims=True)
    return x - np.log(np.exp(x).sum(-1, keepdims=True))


class Known:
    """The words to listen for, and which pieces would go on spelling them."""

    def __init__(self, pieces: list[str], words: list[str]):
        self.size = [len(p) for p in pieces]
        self.next: list[dict[int, list[int]]] = []
        self.first: list[int] = []
        for word in words:
            w = "▁" + "▁".join(word.split())
            at = {n: [k for k, p in enumerate(pieces) if p not in ("", "▁") and p[0] != "<" and w.startswith(p, n)] for n in range(len(w))}
            self.next.append(at)
            self.first += at[0]
        self.first = sorted(set(self.first))

    def push(self, scores: np.ndarray, open_: set) -> np.ndarray:
        out = scores.copy()
        out[self.first] += FIRST
        for w, n in open_:
            for k in self.next[w][n]:
                out[k] = max(out[k], scores[k] + GO_ON)
        return out

    def after(self, open_: set, piece: int) -> set:
        """Which words are half spelled now."""
        out = set()
        for w, n in [(w, 0) for w in range(len(self.next))] + list(open_):
            if piece in self.next[w][n] and n + self.size[piece] in self.next[w]:
                out.add((w, n + self.size[piece]))
        return out


class Parakeet:
    def __init__(self, folder: Path, threads: int = 8, words: list[str] | None = None):
        self.folder, self.threads, self.words = Path(folder), threads, words or []
        self._lock = threading.Lock()
        self._enc = None

    def _get(self) -> None:
        """Download the model once (650 MB). Each file is checked before it's used."""
        self.folder.mkdir(parents=True, exist_ok=True)
        for name, sha in FILES.items():
            file = self.folder / name
            if file.exists():
                continue
            import urllib.request

            log.info("downloading the hearing once: %s", name)
            tmp, seen = file.with_suffix(".part"), hashlib.sha256()
            with urllib.request.urlopen(_FROM + name, timeout=60) as r, open(tmp, "wb") as out:
                while block := r.read(1 << 20):
                    seen.update(block)
                    out.write(block)
            if seen.hexdigest() != sha:
                tmp.unlink(missing_ok=True)
                raise RuntimeError(f"{name} didn't download correctly")
            tmp.replace(file)

    def load(self) -> "Parakeet":
        with self._lock:
            if self._enc is not None:
                return self
            import onnxruntime as ort

            self._get()

            def session(name: str, threads: int):
                o = ort.SessionOptions()
                o.intra_op_num_threads = threads
                o.log_severity_level = 3
                return ort.InferenceSession(str(self.folder / name), o, providers=["CPUExecutionProvider"])

            self._pre, self._dec = session("nemo128.onnx", 1), session("decoder_joint-model.int8.onnx", 1)
            lines = (self.folder / "vocab.txt").read_text(encoding="utf-8").splitlines()
            self.pieces = [line.rsplit(" ", 1)[0] for line in lines if line]
            self._blank = self.pieces.index("<blk>")
            shape = {x.name: x.shape for x in self._dec.get_inputs()}["input_states_1"]
            self._zero = (np.zeros((shape[0], 1, shape[2]), np.float32),) * 2
            where = {p: n for n, p in enumerate(self.pieces)}
            self._names = [[where[p] for p in way] for way in NAME]
            self._marks = {n for n, p in enumerate(self.pieces) if p in (".", ",", "?", "!", "▁")}
            self._known = Known(self.pieces, self.words) if self.words else None
            enc = session("encoder-model.int8.onnx", self.threads)
            self._enc = enc
            self._listen(np.zeros(RATE, np.float32))  # the first time is slow
            return self

    # ----- the three steps: sound -> what was heard -> words -----
    def _listen(self, audio: np.ndarray) -> np.ndarray:
        feats, size = self._pre.run(None, {"waveforms": audio[None], "waveforms_lens": np.array([audio.size], np.int64)})
        out, n = self._enc.run(["outputs", "encoded_lengths"], {"audio_signal": feats, "length": size})
        return out[0].T[:int(n[0])]

    def _next(self, heard: np.ndarray, last: int, state):
        """For each step of sound: the score of each piece after `last`, and how many steps to go on."""
        out, a, b = self._dec.run(["outputs", "output_states_1", "output_states_2"], {
            "encoder_outputs": heard.T[None], "targets": np.array([[last]], np.int32), "target_length": np.array([1], np.int32),
            "input_states_1": state[0], "input_states_2": state[1]})
        out = out.reshape(len(heard), -1)
        return out[:, :len(self.pieces)], out[:, len(self.pieces):].argmax(-1), (a, b)

    def _find_name(self, heard: np.ndarray):
        """Where "Hey Vedant," fits best: (its last piece, the state after it, the step to go on from)."""
        heard, best = heard[:int(NAME_BY / STEP)], None
        steps = len(heard)
        for way in self._names:
            state, last, scores, jumps, states = self._zero, self._blank, [], [], []
            for piece in [*way, None]:
                s, j, state = self._next(heard, last, state)
                scores.append(_log_softmax(s))
                jumps.append(j)
                states.append(state)
                last = piece
            # got[k][t]: the best score with k pieces placed and step t next. placed[t]: the last piece just went there.
            got, placed = np.full((len(way) + 1, steps + 1), -np.inf), np.full(steps + 1, -np.inf)
            got[0, 0] = 0.0
            for k, piece in enumerate(way):
                for t in range(steps):
                    here = got[k, t]
                    if here == -np.inf:
                        continue
                    got[k, t + 1] = max(got[k, t + 1], here + max(WAIT, scores[k][t, self._blank]))
                    for jump in {1, int(jumps[k][t])}:
                        to = min(steps, t + jump)
                        if k == len(way) - 1:
                            placed[to] = max(placed[to], here + scores[k][t, piece])
                        else:
                            got[k + 1, to] = max(got[k + 1, to], here + scores[k][t, piece])
            t = int(np.argmax(placed))
            if placed[t] > -np.inf and (best is None or placed[t] / len(way) > best[0]):
                best = (placed[t] / len(way), way[-1], states[-2], t)
        return best

    def _write(self, heard: np.ndarray, at: int, last: int, state) -> tuple[list[int], list[float]]:
        pieces, sure, half, here = [], [], set(), 0
        while at < len(heard):
            s, jump, new = self._next(heard[at:at + 1], last, state)
            s, jump = s[0], int(jump[0])
            piece = int(np.argmax(self._known.push(s, half) if self._known else s))
            if piece != self._blank:
                pieces.append(piece)
                if piece not in self._marks:  # full stop or comma: no matter
                    sure.append(float(_log_softmax(s)[piece]))
                last, state, here = piece, new, here + 1
                if self._known:
                    half = self._known.after(half, piece)
            if jump > 0:
                at, here = at + jump, 0
            elif piece == self._blank or here >= 10:
                at, here = at + 1, 0
        return pieces, sure

    def hear(self, audio: np.ndarray, named: bool = False) -> tuple[str, float]:
        """(the words, how sure it is: 0 = very). named: it starts with "Hey Vedant", which is left out of the words."""
        self.load()
        with self._lock:
            heard = self._listen(np.asarray(audio, dtype=np.float32))
            start = self._find_name(heard) if named and len(heard) > 4 else None
            _, last, state, at = start or (0.0, self._blank, self._zero, 0)
            pieces, sure = self._write(heard, at, last, state)
        text = "".join(self.pieces[p] for p in pieces).replace("▁", " ").strip(" ,")
        return text, float(np.mean(sure)) if sure else 0.0
